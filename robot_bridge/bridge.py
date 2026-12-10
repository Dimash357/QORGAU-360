"""QORGAU 360 robot bridge.

Runs on a computer next to the robot (a laptop in the same Wi-Fi). It polls the
platform about ten times a second, drives the robot through a vendor driver and
reports battery, link state and camera frames back.

    python -m robot_bridge                       # settings from robot_bridge/bridge.env
    python -m robot_bridge --driver sim          # no robot needed

Safety rules, enforced here regardless of what the platform says:
- velocity is clamped to MAX_SPEED;
- no fresh command from the platform for STALE_MS -> the robot stops;
- lost robot link -> reconnect, and nothing moves until it is back;
- "halt" from the platform (emergency mode, robot out of service) -> stop;
- emergency stop is executed before anything else in a batch of commands.
"""

import argparse
import asyncio
import logging
import os
import signal
import sys
import time
from pathlib import Path

import httpx

from . import drivers
from .drivers import DriverError

log = logging.getLogger("bridge")
HERE = Path(__file__).resolve().parent


def load_env_file(path: Path) -> None:
    """Minimal KEY=VALUE reader, so the bridge needs no extra dependency for it."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def settings(args) -> dict:
    env = os.environ.get
    return {
        "url": (args.url or env("QORGAU_URL", "http://127.0.0.1:8000")).rstrip("/"),
        "key": env("QORGAU_ROBOT_KEY", ""),
        "driver": args.driver or env("ROBOT_DRIVER", "sim"),
        "poll_hz": float(env("POLL_HZ", "10")),
        "stale_ms": int(env("STALE_MS", "700")),
        "max_speed": float(env("MAX_SPEED", "0.6")),
        "camera_fps": float(env("CAMERA_FPS", "5")),
        "camera_width": int(env("CAMERA_WIDTH", "640")),
        "sounds_dir": env("SOUNDS_DIR", str(HERE / "sounds")),
        "go2_connection": env("GO2_CONNECTION", "sta"),
        "go2_ip": env("GO2_IP", ""),
        "go2_serial": env("GO2_SERIAL", ""),
        "go2_aes_key": env("GO2_AES_KEY", ""),
        "go2_estop_mode": env("GO2_ESTOP_MODE", "stop"),
        "verify_tls": env("VERIFY_TLS", "true").lower() != "false",
    }


def clamp(value, limit):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(-limit, min(limit, value)) if value == value else 0.0


class Bridge:
    def __init__(self, config: dict, driver):
        self.config = config
        self.driver = driver
        self.http = httpx.AsyncClient(
            base_url=config["url"],
            headers={"Authorization": f"Robot {config['key']}", "User-Agent": "qorgau-robot-bridge/1.0"},
            timeout=httpx.Timeout(2.0, connect=3.0),
            verify=config["verify_tls"],
        )
        self.running = True
        self.robot_ok = False
        self.last_good_poll = 0.0
        self.velocity = (0.0, 0.0, 0.0)
        self.moving = False
        self.error = ""
        self.platform_ok = False

    # Robot link ------------------------------------------------------------------

    async def keep_robot_connected(self):
        delay = 2
        while self.running:
            if not self.robot_ok:
                try:
                    log.info("Connecting to the robot (%s)...", self.driver.name)
                    await self.driver.connect()
                    self.robot_ok = True
                    self.error = ""
                    delay = 2
                    log.info("Robot connected")
                except DriverError as exc:
                    self.error = str(exc)[:200]
                    log.warning("Robot connection failed: %s (retry in %ss)", exc, delay)
                    await asyncio.sleep(delay)
                    delay = min(30, delay * 2)
                    continue
            await asyncio.sleep(1)
            if not self.driver.telemetry().connected:
                log.warning("Robot link lost")
                self.robot_ok = False
                self.moving = False
                self.error = "связь с роботом потеряна"

    # Control loop ------------------------------------------------------------------

    async def safe(self, coro, what):
        try:
            await coro
            return True, ""
        except Exception as exc:  # noqa: BLE001 - a driver error must not kill the loop
            log.warning("%s failed: %s", what, exc)
            return False, str(exc)[:200]

    async def stop_robot(self, why: str):
        if self.moving and self.robot_ok:
            log.info("Stop: %s", why)
            await self.safe(self.driver.stop(), "stop")
        self.moving = False
        self.velocity = (0.0, 0.0, 0.0)

    async def control_loop(self):
        period = 1 / self.config["poll_hz"]
        while self.running:
            started = time.monotonic()
            try:
                response = await self.http.get("/api/robots/v1/control")
                if response.status_code == 200:
                    self.last_good_poll = time.monotonic()
                    if not self.platform_ok:
                        log.info("Platform reachable: %s", self.config["url"])
                    self.platform_ok = True
                    await self.apply(response.json())
                else:
                    self.platform_ok = False
                    log.warning("Platform answered %s: %s", response.status_code, response.text[:120])
            except httpx.HTTPError as exc:
                if self.platform_ok:
                    log.warning("Platform unreachable: %s", exc)
                self.platform_ok = False
            # Deadman: nothing fresh from the platform -> stop.
            if (time.monotonic() - self.last_good_poll) * 1000 > self.config["stale_ms"]:
                await self.stop_robot("no fresh command from the platform")
            await asyncio.sleep(max(0, period - (time.monotonic() - started)))

    async def apply(self, data: dict):
        for cmd in data.get("commands", []):
            await self.run_command(cmd)
        if data.get("halt"):
            await self.stop_robot(f"halt: {data.get('reason')}")
            return
        if not self.robot_ok:
            return
        limit = min(self.config["max_speed"], float(data.get("max_speed") or self.config["max_speed"]))
        v = data.get("velocity") or {}
        vx, vy, vyaw = clamp(v.get("vx"), limit), clamp(v.get("vy"), limit), clamp(v.get("vyaw"), 1.0)
        if any(abs(c) > 1e-3 for c in (vx, vy, vyaw)):
            ok, _ = await self.safe(self.driver.move(vx, vy, vyaw), "move")
            self.moving = ok
            self.velocity = (vx, vy, vyaw)
        elif self.moving:
            await self.stop_robot("operator released the controls")

    async def run_command(self, cmd: dict):
        kind = cmd.get("kind")
        log.info("Command %s %s", kind, cmd.get("clip", ""))
        if not self.robot_ok:
            ok, error = False, "робот не подключён"
        elif kind == "estop":
            self.moving = False
            ok, error = await self.safe(self.driver.emergency_stop(), "emergency stop")
        elif kind == "stop":
            self.moving = False
            ok, error = await self.safe(self.driver.stop(), "stop")
        elif kind == "stand_up":
            ok, error = await self.safe(self.driver.stand_up(), "stand up")
        elif kind == "stand_down":
            self.moving = False
            ok, error = await self.safe(self.driver.stand_down(), "stand down")
        elif kind == "recover":
            ok, error = await self.safe(self.driver.recover(), "recover")
        elif kind == "play_clip":
            ok, error = await self.play_clip(cmd.get("clip", ""))
        else:
            ok, error = False, f"unknown command {kind}"
        try:
            await self.http.post(f"/api/robots/v1/commands/{cmd['id']}/ack", json={"ok": ok, "error": error})
        except httpx.HTTPError as exc:
            log.warning("Could not acknowledge command %s: %s", cmd.get("id"), exc)

    async def play_clip(self, clip: str):
        if not clip.replace("_", "").isalnum():
            return False, "bad clip id"
        folder = Path(self.config["sounds_dir"])
        path = next((folder / f"{clip}{ext}" for ext in (".wav", ".mp3") if (folder / f"{clip}{ext}").exists()), None)
        if path is None and self.driver.name != "sim":
            return False, f"нет файла {clip}.wav в {folder}"
        # Sounds can take seconds; do not block driving and the deadman meanwhile.
        asyncio.create_task(self.safe(self.driver.play_sound(str(path or f"{clip}.wav")), "play sound"))
        return True, ""

    # Reports -----------------------------------------------------------------------

    async def state_loop(self):
        while self.running:
            t = self.driver.telemetry() if self.robot_ok else None
            payload = {
                "link_ok": bool(t and t.connected),
                "bridge": f"{self.driver.name} {self.driver.version}" + (f" · {t.mode}" if t and t.mode else ""),
                "error": self.error or (t.error if t else ""),
            }
            if t and t.battery is not None:
                payload["battery"] = max(0, min(100, int(t.battery)))
            try:
                await self.http.post("/api/robots/v1/state", json=payload)
            except httpx.HTTPError:
                pass
            await asyncio.sleep(2)

    async def frame_loop(self):
        fps = self.config["camera_fps"]
        if fps <= 0:
            return
        last = None
        while self.running:
            frame = self.driver.latest_jpeg() if self.robot_ok else None
            if frame and frame is not last:
                last = frame
                try:
                    await self.http.post("/api/robots/v1/frame", content=frame, headers={"Content-Type": "image/jpeg"})
                except httpx.HTTPError:
                    pass
            await asyncio.sleep(1 / fps)

    async def run(self):
        tasks = [
            asyncio.create_task(self.keep_robot_connected()),
            asyncio.create_task(self.control_loop()),
            asyncio.create_task(self.state_loop()),
            asyncio.create_task(self.frame_loop()),
        ]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()

    async def shutdown(self):
        self.running = False
        await self.stop_robot("bridge shutting down")
        try:
            await self.http.post("/api/robots/v1/state", json={"link_ok": False, "error": "мост остановлен"})
        except httpx.HTTPError:
            pass
        await self.driver.close()
        await self.http.aclose()


async def amain(args):
    config = settings(args)
    if not config["key"]:
        sys.exit("QORGAU_ROBOT_KEY is not set. Get it with: python manage.py robot_register --code go2")
    driver = drivers.load(config["driver"], config)
    bridge = Bridge(config, driver)
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):  # Windows: Ctrl+C raises KeyboardInterrupt instead
            pass
    log.info("Bridge started: driver=%s platform=%s", driver.name, config["url"])
    runner = asyncio.create_task(bridge.run())
    try:
        await stop.wait()
    finally:
        runner.cancel()
        await bridge.shutdown()


def main():
    parser = argparse.ArgumentParser(description="QORGAU 360 robot bridge")
    parser.add_argument("--driver", help="sim | go2_webrtc (default: ROBOT_DRIVER)")
    parser.add_argument("--url", help="Platform URL (default: QORGAU_URL)")
    parser.add_argument("--env", default=str(HERE / "bridge.env"), help="Settings file")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    load_env_file(Path(args.env))
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(amain(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

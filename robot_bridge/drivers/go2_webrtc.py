"""Unitree Go2 over WebRTC (Wi-Fi), the same channel the Unitree Go app uses.

Library: unitree_webrtc_connect (https://github.com/legion1581/unitree_webrtc_connect),
works with Go2 AIR / PRO / EDU without firmware changes.

Settings (environment or bridge.env):
  GO2_CONNECTION   sta (robot and laptop in the same Wi-Fi, default) | ap (laptop joined the robot's own Wi-Fi)
  GO2_IP           robot IP in that Wi-Fi (sta), e.g. 192.168.1.120 — see your router or the Unitree app
  GO2_SERIAL       instead of GO2_IP: serial number, the robot is found by multicast
  GO2_AES_KEY      32 hex chars; required on Go2 firmware 1.1.15 and newer
                   (get it once: unitree-fetch-aes-key --email ... --password ... --device-type Go2)
  GO2_ESTOP_MODE   stop (default: stop walking, keep standing) | damp (motors off: the robot drops!)

Status: written against the library's API and examples, not yet tried on our robot.
Check each step from docs/robot-dog.md the first time you connect.
"""

import asyncio
import io
import json
import logging
import time

from .base import Driver, DriverError, RobotTelemetry

log = logging.getLogger("bridge.go2")

REQUEST_TIMEOUT = 2.0
MOVE_TIMEOUT = 0.5


class Go2WebRTCDriver(Driver):
    name = "go2-webrtc"
    version = "1.0"

    def __init__(self, config: dict):
        super().__init__(config)
        self.conn = None
        self.battery = None
        self.mode = ""
        self.error = ""
        self._jpeg = None
        self._moving = False
        self._last_frame_at = 0.0
        self._lock = asyncio.Lock()

    # Connection --------------------------------------------------------------

    async def connect(self) -> None:
        try:
            from unitree_webrtc_connect import RTC_TOPIC, SPORT_CMD, UnitreeWebRTCConnection, WebRTCConnectionMethod
        except ImportError as exc:
            raise DriverError("Install the driver: pip install -r robot_bridge/requirements-go2.txt") from exc
        self.RTC_TOPIC, self.SPORT_CMD = RTC_TOPIC, SPORT_CMD

        kind = (self.config.get("go2_connection") or "sta").lower()
        kwargs = {}
        if self.config.get("go2_aes_key"):
            kwargs["aes_128_key"] = self.config["go2_aes_key"]
        if kind == "ap":
            self.conn = UnitreeWebRTCConnection(WebRTCConnectionMethod.LocalAP, **kwargs)
        elif self.config.get("go2_ip"):
            self.conn = UnitreeWebRTCConnection(WebRTCConnectionMethod.LocalSTA, ip=self.config["go2_ip"], **kwargs)
        elif self.config.get("go2_serial"):
            self.conn = UnitreeWebRTCConnection(
                WebRTCConnectionMethod.LocalSTA, serialNumber=self.config["go2_serial"], **kwargs
            )
        else:
            raise DriverError("Set GO2_IP (or GO2_SERIAL, or GO2_CONNECTION=ap)")

        try:
            await asyncio.wait_for(self.conn.connect(), timeout=30)
        except Exception as exc:  # the library raises plain exceptions
            raise DriverError(f"WebRTC connection failed: {exc}") from exc

        await self._ensure_normal_mode()
        self._subscribe_state()
        if self.config.get("camera_fps", 5):
            self._start_video()
        log.info("Connected to Go2")

    async def close(self) -> None:
        if self.conn is not None:
            try:
                await self.stop()
                await self.conn.disconnect()
            except Exception:  # noqa: BLE001 - best effort on shutdown
                pass

    @property
    def connected(self) -> bool:
        return bool(self.conn and getattr(self.conn, "isConnected", False))

    # Requests ----------------------------------------------------------------

    async def _request(self, topic_key: str, api_id: int, parameter=None, timeout=REQUEST_TIMEOUT):
        if not self.connected:
            raise DriverError("robot not connected")
        options = {"api_id": api_id}
        if parameter is not None:
            options["parameter"] = parameter
        pub_sub = self.conn.datachannel.pub_sub
        return await asyncio.wait_for(pub_sub.publish_request_new(self.RTC_TOPIC[topic_key], options), timeout=timeout)

    async def _sport(self, command: str, parameter=None, timeout=REQUEST_TIMEOUT):
        return await self._request("SPORT_MOD", self.SPORT_CMD[command], parameter, timeout)

    async def _ensure_normal_mode(self) -> None:
        """Sport commands work in the 'normal' motion mode (the app's default)."""
        try:
            response = await self._request("MOTION_SWITCHER", 1001)  # get current mode
            data = json.loads(response["data"]["data"])
            self.mode = data.get("name", "")
            if self.mode != "normal":
                await self._request("MOTION_SWITCHER", 1002, {"name": "normal"}, timeout=10)  # select mode
                await asyncio.sleep(5)  # the robot needs a few seconds to switch
                self.mode = "normal"
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not check the motion mode: %s", exc)

    def _subscribe_state(self) -> None:
        def on_low_state(message):
            try:
                self.battery = int(message["data"]["bms_state"]["soc"])
            except (KeyError, TypeError, ValueError):
                pass

        try:
            self.conn.datachannel.pub_sub.subscribe(self.RTC_TOPIC["LOW_STATE"], on_low_state)
        except Exception as exc:  # noqa: BLE001
            log.warning("Battery state unavailable: %s", exc)

    def _start_video(self) -> None:
        fps = float(self.config.get("camera_fps", 5))
        width = int(self.config.get("camera_width", 640))

        async def on_track(track):
            while True:
                frame = await track.recv()
                now = time.monotonic()
                if now - self._last_frame_at < 1 / fps:
                    continue
                self._last_frame_at = now
                try:
                    self._jpeg = await asyncio.to_thread(_to_jpeg, frame, width)
                except Exception as exc:  # noqa: BLE001
                    log.debug("frame skipped: %s", exc)

        self.conn.video.switchVideoChannel(True)
        self.conn.video.add_track_callback(on_track)

    # Driver interface ----------------------------------------------------------

    async def move(self, vx, vy, vyaw) -> None:
        if abs(vx) < 1e-3 and abs(vy) < 1e-3 and abs(vyaw) < 1e-3:
            if self._moving:
                await self.stop()
            return
        self._moving = True
        await self._sport("Move", {"x": vx, "y": vy, "z": vyaw}, timeout=MOVE_TIMEOUT)

    async def stop(self) -> None:
        self._moving = False
        await self._sport("StopMove")

    async def emergency_stop(self) -> None:
        self._moving = False
        if (self.config.get("go2_estop_mode") or "stop") == "damp":
            await self._sport("Damp")
        else:
            await self._sport("StopMove")

    async def stand_up(self) -> None:
        await self._sport("StandUp")
        await asyncio.sleep(1)
        await self._sport("BalanceStand")  # walking needs balance stand after a locked stand-up

    async def stand_down(self) -> None:
        await self.stop()
        await self._sport("StandDown")

    async def recover(self) -> None:
        await self._sport("RecoveryStand", timeout=10)

    async def play_sound(self, path: str) -> None:
        """Play a short MP3/WAV through the robot speaker (megaphone mode, Go2 PRO/EDU)."""
        from unitree_webrtc_connect.webrtc_audiohub import WebRTCAudioHub

        hub = WebRTCAudioHub(self.conn)
        await hub.enter_megaphone()
        try:
            await hub.upload_megaphone(path)
        finally:
            await asyncio.sleep(0.5)
            await hub.exit_megaphone()

    def telemetry(self) -> RobotTelemetry:
        return RobotTelemetry(connected=self.connected, battery=self.battery, mode=self.mode, error=self.error)

    def latest_jpeg(self):
        return self._jpeg


def _to_jpeg(frame, width: int) -> bytes:
    image = frame.to_image()  # PyAV frame -> PIL image
    if image.width > width:
        image = image.resize((width, round(image.height * width / image.width)))
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=70)
    return buf.getvalue()

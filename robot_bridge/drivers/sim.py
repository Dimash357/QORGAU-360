"""Simulated robot: lets the whole chain (platform -> bridge -> robot) run without hardware.

It integrates the commanded velocity into a position, drains the battery while
walking and draws a camera picture: a floor grid seen from the robot, with the
pose and the current command written on it. Everything it shows is labelled
as a simulation.
"""

import asyncio
import io
import math
import time

from .base import Driver, DriverError, RobotTelemetry

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # camera picture is optional
    Image = None


def _font(size: int):
    # A font with Cyrillic: Arial on Windows, DejaVu on Linux; Pillow's own as a last resort.
    for name in ("arial.ttf", "DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "Arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


class SimDriver(Driver):
    name = "sim"
    version = "1.0"

    def __init__(self, config: dict):
        super().__init__(config)
        self.connected = False
        self.standing = True
        self.x = self.y = self.yaw = 0.0
        self.v = (0.0, 0.0, 0.0)
        self.battery = 87.0
        self.last = time.monotonic()
        self.status_text = "стоит"
        self.sound = ""
        self.sound_until = 0.0
        self._jpeg = None
        self._task = None

    async def connect(self) -> None:
        await asyncio.sleep(0.2)
        if self.config.get("sim_fail_connect"):
            raise DriverError("simulated connection failure")
        self.connected = True
        self._task = asyncio.create_task(self._camera_loop())

    async def close(self) -> None:
        self.connected = False
        if self._task:
            self._task.cancel()

    def _integrate(self) -> None:
        now = time.monotonic()
        dt = min(0.5, now - self.last)
        self.last = now
        vx, vy, vyaw = self.v
        self.yaw += vyaw * dt
        self.x += (vx * math.cos(self.yaw) - vy * math.sin(self.yaw)) * dt
        self.y += (vx * math.sin(self.yaw) + vy * math.cos(self.yaw)) * dt
        moving = any(abs(c) > 1e-3 for c in self.v)
        self.battery = max(0.0, self.battery - dt * (0.02 if moving else 0.002))

    async def move(self, vx, vy, vyaw) -> None:
        self._integrate()
        if not self.standing:
            self.v = (0.0, 0.0, 0.0)
            return
        self.v = (vx, vy, vyaw)
        self.status_text = "идёт" if any(abs(c) > 1e-3 for c in self.v) else "стоит"

    async def stop(self) -> None:
        self._integrate()
        self.v = (0.0, 0.0, 0.0)
        if self.standing:
            self.status_text = "стоит"

    async def emergency_stop(self) -> None:
        await self.stop()
        self.status_text = "АВАРИЙНАЯ ОСТАНОВКА"

    async def stand_up(self) -> None:
        await asyncio.sleep(0.5)
        self.standing = True
        self.status_text = "стоит"

    async def stand_down(self) -> None:
        await self.stop()
        await asyncio.sleep(0.5)
        self.standing = False
        self.status_text = "лежит"

    async def recover(self) -> None:
        await self.stand_up()

    async def play_sound(self, path: str) -> None:
        self.sound = path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        self.sound_until = time.monotonic() + 3

    def telemetry(self) -> RobotTelemetry:
        self._integrate()
        return RobotTelemetry(
            connected=self.connected,
            battery=round(self.battery),
            mode=self.status_text,
            extra={"x": round(self.x, 2), "y": round(self.y, 2), "yaw": round(math.degrees(self.yaw))},
        )

    def latest_jpeg(self):
        return self._jpeg

    # Camera ------------------------------------------------------------------

    async def _camera_loop(self) -> None:
        fps = float(self.config.get("camera_fps", 5))
        while self.connected:
            if Image is not None:
                self._integrate()
                self._jpeg = await asyncio.to_thread(self._render)
            await asyncio.sleep(1 / fps)

    def _render(self) -> bytes:
        w, h = 640, 360
        horizon = h * 0.42
        img = Image.new("RGB", (w, h), (15, 23, 42))
        d = ImageDraw.Draw(img)
        if not hasattr(self, "_fonts"):
            self._fonts = (_font(15), _font(13))
        big, small = self._fonts
        d.rectangle([0, horizon, w, h], fill=(30, 41, 59))
        # Floor grid seen from a camera 0.3 m above the floor, looking forward.
        cam_h, focal = 0.3, 420.0
        cos_y, sin_y = math.cos(self.yaw), math.sin(self.yaw)

        def project(px, py):
            dx, dy = px - self.x, py - self.y
            fwd = dx * cos_y + dy * sin_y
            left = -dx * sin_y + dy * cos_y
            if fwd < 0.15:
                return None
            return (w / 2 - focal * left / fwd, horizon + focal * cam_h / fwd)

        step = 0.5
        cx, cy = round(self.x / step) * step, round(self.y / step) * step
        span = 8.0
        n = int(span / step)
        for i in range(-n, n + 1):
            for horizontal in (True, False):
                pts = []
                for j in range(-n * 4, n * 4 + 1):
                    t = j * step / 4
                    p = project(cx + i * step, cy + t) if horizontal else project(cx + t, cy + i * step)
                    if p and -w < p[0] < 2 * w and p[1] < h * 2:
                        pts.append(p)
                if len(pts) > 1:
                    d.line(pts, fill=(71, 85, 105), width=1)
        # Overlay.
        d.rectangle([0, 0, w, 28], fill=(37, 99, 235))
        d.text((10, 6), "СИМУЛЯТОР КАМЕРЫ · QORGAU 360", fill=(255, 255, 255), font=big)
        d.text((w - 80, 6), time.strftime("%H:%M:%S"), fill=(255, 255, 255), font=big)
        vx, vy, vyaw = self.v
        lines = [
            f"Состояние: {self.status_text}",
            f"Позиция: x={self.x:+.2f} м  y={self.y:+.2f} м  курс={math.degrees(self.yaw):+.0f}°",
            f"Команда: vx={vx:+.2f}  vy={vy:+.2f}  поворот={vyaw:+.2f}",
            f"Заряд: {self.battery:.0f}%",
        ]
        for k, line in enumerate(lines):
            d.text((10, h - 78 + k * 18), line, fill=(226, 232, 240), font=small)
        if time.monotonic() < self.sound_until:
            d.rectangle([w - 260, 40, w - 10, 66], fill=(245, 158, 11))
            d.text((w - 250, 45), f"Динамик: {self.sound}", fill=(15, 23, 42), font=small)
        # Crosshair.
        d.line([(w / 2 - 12, horizon), (w / 2 + 12, horizon)], fill=(96, 165, 250), width=2)
        d.line([(w / 2, horizon - 12), (w / 2, horizon + 12)], fill=(96, 165, 250), width=2)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=70)
        return buf.getvalue()

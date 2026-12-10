"""The interface every robot driver implements. All methods are async."""

from dataclasses import dataclass, field


class DriverError(Exception):
    pass


@dataclass
class RobotTelemetry:
    connected: bool = False
    battery: int | None = None  # 0..100
    mode: str = ""  # vendor motion mode, for the operator
    error: str = ""
    extra: dict = field(default_factory=dict)


class Driver:
    name = "base"
    version = "1.0"

    def __init__(self, config: dict):
        self.config = config

    async def connect(self) -> None:
        """Open the connection to the robot. Raise DriverError when it fails."""
        raise NotImplementedError

    async def close(self) -> None:
        pass

    async def move(self, vx: float, vy: float, vyaw: float) -> None:
        """Body velocity: vx forward m/s, vy left m/s, vyaw counter-clockwise rad/s.
        Called about ten times a second while the operator drives."""
        raise NotImplementedError

    async def stop(self) -> None:
        """Stop walking and keep standing."""
        raise NotImplementedError

    async def emergency_stop(self) -> None:
        """Stop at once. Must work even if other calls are hanging."""
        await self.stop()

    async def stand_up(self) -> None:
        raise NotImplementedError

    async def stand_down(self) -> None:
        raise NotImplementedError

    async def recover(self) -> None:
        """Get up after a fall."""
        raise NotImplementedError

    async def play_sound(self, path: str) -> None:
        raise DriverError("This robot has no speaker support")

    def telemetry(self) -> RobotTelemetry:
        raise NotImplementedError

    def latest_jpeg(self) -> bytes | None:
        """The newest camera frame as JPEG, or None."""
        return None

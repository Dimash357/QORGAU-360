"""Robot drivers. Each one wraps a vendor SDK behind the same small interface."""

from .base import Driver, DriverError, RobotTelemetry


def load(name: str, config: dict) -> Driver:
    if name == "sim":
        from .sim import SimDriver

        return SimDriver(config)
    if name == "go2_webrtc":
        from .go2_webrtc import Go2WebRTCDriver

        return Go2WebRTCDriver(config)
    raise DriverError(f"Unknown driver: {name!r}. Use 'sim' or 'go2_webrtc'.")


__all__ = ["Driver", "DriverError", "RobotTelemetry", "load"]

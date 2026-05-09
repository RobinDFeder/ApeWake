import sys
from .base import SleepBackend


def get_backend() -> SleepBackend:
    """Detect the current OS and return the appropriate backend."""
    if sys.platform == "darwin":
        from .macos import MacOSBackend
        return MacOSBackend()
    elif sys.platform.startswith("linux"):
        from .linux import LinuxBackend
        return LinuxBackend()
    elif sys.platform == "win32":
        from .windows import WindowsBackend
        return WindowsBackend()
    else:
        raise RuntimeError(
            f"Unsupported platform: {sys.platform!r}\n"
            "ApeAwake supports macOS, Linux, and Windows."
        )


__all__ = ["get_backend", "SleepBackend"]
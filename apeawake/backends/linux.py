import shutil
import subprocess
from .base import SleepBackend


class LinuxBackend(SleepBackend):
    """
    Prevents sleep on Linux using the best available mechanism:

    1. systemd-inhibit  — preferred; works on most modern distros.
       Acquires an inhibitor lock for sleep AND lid-switch handling.
       Spawns `sleep infinity` under the inhibitor so the lock is held
       as long as our background process lives.

    2. xdg-screensaver  — fallback for non-systemd environments.
       Only prevents screensaver/display sleep; does not handle lid close.
       We warn the user about this limitation.

    Note: For lid-close specifically, systemd-inhibit with
    --what=handle-lid-switch is required. Without systemd this tool
    cannot reliably prevent lid-close sleep on Linux.
    """

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._using_xdg = False

    def acquire(self) -> None:
        if self._proc is not None:
            return

        if shutil.which("systemd-inhibit"):
            self._proc = subprocess.Popen(
                [
                    "systemd-inhibit",
                    "--what=sleep:idle:handle-lid-switch",
                    "--who=ApeAwake",
                    "--why=AI agent task in progress",
                    "--mode=block",
                    "sleep", "infinity",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif shutil.which("xdg-screensaver"):
            import os
            self._using_xdg = True
            # xdg-screensaver suspend requires a window XID; we use reset in a loop instead
            self._proc = subprocess.Popen(
                ["bash", "-c", "while true; do xdg-screensaver reset; sleep 30; done"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            print(
                "⚠  systemd-inhibit not found; using xdg-screensaver fallback.\n"
                "   Screensaver will be suppressed but lid-close sleep may still occur."
            )
        else:
            raise RuntimeError(
                "No supported sleep-prevention tool found.\n"
                "Install systemd (systemd-inhibit) or xdg-utils (xdg-screensaver)."
            )

    def release(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None

    def name(self) -> str:
        if self._using_xdg:
            return "xdg-screensaver (Linux fallback)"
        return "systemd-inhibit (Linux)"
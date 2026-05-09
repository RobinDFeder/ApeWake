import ctypes
import threading
from .base import SleepBackend

# Windows execution state flags
ES_CONTINUOUS       = 0x80000000
ES_SYSTEM_REQUIRED  = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002
ES_AWAYMODE_REQUIRED = 0x00000040  # Prevents sleep even on lid close


class WindowsBackend(SleepBackend):
    """
    Prevents sleep on Windows using SetThreadExecutionState (kernel32).

    ES_CONTINUOUS       — keep the state set until explicitly cleared
    ES_SYSTEM_REQUIRED  — prevent system idle sleep
    ES_AWAYMODE_REQUIRED — prevent sleep on lid close (Away Mode)

    The call must be made from the same thread periodically, so we run
    a keep-alive thread that re-asserts the flags every 30 seconds.
    Releasing sets ES_CONTINUOUS alone, which clears all prior flags.
    """

    def __init__(self) -> None:
        self._active = False
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    def acquire(self) -> None:
        if self._active:
            return
        self._active = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._keep_alive, daemon=True)
        self._thread.start()

    def _keep_alive(self) -> None:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED
        while not self._stop_event.is_set():
            kernel32.SetThreadExecutionState(flags)
            self._stop_event.wait(timeout=30)
        # Release: set only ES_CONTINUOUS to clear all previous flags
        kernel32.SetThreadExecutionState(ES_CONTINUOUS)

    def release(self) -> None:
        if not self._active:
            return
        self._active = False
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def name(self) -> str:
        return "SetThreadExecutionState (Windows)"
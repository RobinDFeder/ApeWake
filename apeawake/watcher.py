import os
import time
import signal
import sys
from typing import Callable, Optional


def pid_is_alive(pid: int) -> bool:
    """
    Cross-platform check for whether a PID is still running.

    On Unix: os.kill(pid, 0) sends no signal but raises if the process
    doesn't exist or we lack permission (permission error = process exists).
    On Windows: use OpenProcess to check for existence.
    """
    if sys.platform == "win32":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(  # type: ignore[attr-defined]
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid
        )
        if not handle:
            return False
        exit_code = ctypes.c_ulong(0)
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))  # type: ignore[attr-defined]
        ctypes.windll.kernel32.CloseHandle(handle)  # type: ignore[attr-defined]
        STILL_ACTIVE = 259
        return exit_code.value == STILL_ACTIVE
    else:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True


def watch_pid(
    pid: int,
    poll_interval: float = 2.0,
    on_alive: Optional[Callable[[], None]] = None,
    on_exit: Optional[Callable[[], None]] = None,
) -> None:
    """
    Block until `pid` is no longer alive, polling every `poll_interval` seconds.

    Calls `on_alive()` each poll cycle while the process is running (optional).
    Calls `on_exit()` once when the process is gone (optional).

    Handles SIGINT/SIGTERM gracefully by calling on_exit() and returning.
    """
    exited_cleanly = False

    def _handle_signal(signum, frame):
        nonlocal exited_cleanly
        exited_cleanly = True
        if on_exit:
            on_exit()
        sys.exit(0)

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    while True:
        if not pid_is_alive(pid):
            if on_exit:
                on_exit()
            return
        if on_alive:
            on_alive()
        time.sleep(poll_interval)


def watch_pid_cpu_idle(
    pid: int,
    idle_threshold: float = 60.0,
    poll_interval: float = 5.0,     
    cpu_threshold: float = 2.0, 
    on_idle: Optional[Callable[[], None]] = None,
    on_exit: Optional[Callable[[], None]] = None,
) -> None:
    """
    Block until pid has been CPU-idle for idle_threshold seconds, or exits.

    Calls on_idle() once when the idle threshold is reached.
    Calls on_exit() once when the process exits (without reaching idle threshold).
    Activity resets the idle timer.
    """
    from .cpu import is_cpu_active

    idle_since: Optional[float] = None

    while True:
        if not pid_is_alive(pid):
            if on_exit:
                on_exit()
            return

        if is_cpu_active(pid, threshold=cpu_threshold):
            idle_since = None
        else:
            if idle_since is None:
                idle_since = time.monotonic()
            elif time.monotonic() - idle_since >= idle_threshold:
                if on_idle:
                    on_idle()
                return

        time.sleep(poll_interval)

"""
BackgroundMonitor — runs as a detached child process (Process C).

Responsibilities:
  - Acquire and hold the sleep lock while Claude is running
  - Monitor Claude's CPU usage via watch_pid_cpu_idle
  - Write a signal file when idle threshold is reached or Claude exits
  - Log activity to /tmp/apeawake_<pid>.log
  - Release the sleep lock in all exit paths (try/finally)
"""

import os
import sys
import time
from typing import Optional


class BackgroundMonitor:
    def start(
        self,
        claude_pid: int,
        approval_mode: str,
        working_dir: str,
        idle_threshold: float,
        log_path: str,
    ) -> None:
        # Fully detach from terminal
        try:
            os.setsid()
        except OSError:
            pass
        devnull = os.open(os.devnull, os.O_RDWR)
        os.dup2(devnull, 0)
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)
        os.close(devnull)

        signal_path = f"/tmp/apeawake_{claude_pid}.done"

        def _log(msg: str) -> None:
            try:
                with open(log_path, "a") as f:
                    f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
            except OSError:
                pass

        from .backends import get_backend
        from .watcher import watch_pid_cpu_idle, pid_is_alive
        from .cpu import is_cpu_active

        backend = get_backend()
        try:
            backend.acquire()
            _log(f"sleep lock acquired for claude PID {claude_pid}")
            _log(f"approval_mode={approval_mode} idle_threshold={idle_threshold}s")

            def _on_idle() -> None:
                _log("CPU idle threshold reached — writing signal file")
                try:
                    with open(signal_path, "w") as f:
                        f.write("idle\n")
                except OSError as e:
                    _log(f"could not write signal file: {e}")

            def _on_exit() -> None:
                _log("claude process exited — writing signal file")
                try:
                    with open(signal_path, "w") as f:
                        f.write("exit\n")
                except OSError as e:
                    _log(f"could not write signal file: {e}")

            # Phase 1: Wait for Claude to become active at least once
            # This prevents false-triggering if user takes >60s to type first prompt
            _log("waiting for Claude to become active for the first time...")
            became_active = False
            while pid_is_alive(claude_pid):
                if is_cpu_active(claude_pid, threshold=2.0):
                    became_active = True
                    _log("Claude became active — starting idle monitoring")
                    break
                time.sleep(2.0)

            if not became_active:
                _log("Claude exited before becoming active")
                _on_exit()
                return

            # Phase 2: Now watch for idle — Claude was active, now wait for it to go quiet
            watch_pid_cpu_idle(
                claude_pid,
                idle_threshold=idle_threshold,
                on_idle=_on_idle,
                on_exit=_on_exit,
            )
            _log("monitoring complete")

        except Exception as e:
            _log(f"monitor error: {e}")
        finally:
            try:
                backend.release()
                _log("sleep lock released")
            except Exception as e:
                _log(f"failed to release sleep lock: {e}")

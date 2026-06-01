"""
Session — three-phase orchestrator.

Phase 1 (Process A):  ConfigApp Textual TUI — user picks approval mode.
Phase 2 (Process B):  PTY relay for Claude Code.
         (Process C):  BackgroundMonitor — sleep lock + CPU idle detection.
         (Process D):  Claude Code itself (exec'd by B).
Phase 3 (Process A):  DiffApp Textual TUI — review changes.

Terminal ownership:
  Phase 1 → Textual owns it, restores on exit.
  Phase 2 → Process B (relay) owns it in raw mode, restores on exit.
  Phase 3 → Textual owns it again.
"""

from __future__ import annotations

import os
import re
import select
import shutil
import signal
import sys
import time
from typing import Optional

from .approver import ApprovalMode, looks_like_prompt, should_auto_approve
from .backends import get_backend
from .diff import DiffManager


# ── prompt detection patterns (used inside the relay) ────────────────────────

_PROMPT_PATTERNS = [
    re.compile(rb"\x1b\]777;notify;Claude Code"),
    re.compile(rb"Claude needs your permission"),
    re.compile(rb"Do you want to"),
    re.compile(rb"Would you like"),
]

_EDIT_PATTERNS = [
    re.compile(rb"Bash", re.IGNORECASE),
    re.compile(rb"bash_tool", re.IGNORECASE),
    re.compile(rb"edit", re.IGNORECASE),
    re.compile(rb"write.*file", re.IGNORECASE),
    re.compile(rb"create.*file", re.IGNORECASE),
]


def _is_prompt(data: bytes) -> bool:
    return any(p.search(data) for p in _PROMPT_PATTERNS)


def _is_edit_prompt(data: bytes) -> bool:
    return any(p.search(data) for p in _EDIT_PATTERNS)


# ── terminal size helpers ─────────────────────────────────────────────────────

def _get_winsize() -> bytes:
    import struct, fcntl, termios
    try:
        buf = fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\x00" * 8)
        return buf
    except Exception:
        import struct
        return struct.pack("HHHH", 24, 80, 0, 0)


def _set_pty_size(master_fd: int) -> None:
    import fcntl, termios
    try:
        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, _get_winsize())
    except Exception:
        pass


# ── Process B: PTY relay ──────────────────────────────────────────────────────

def _run_relay(claude_cmd: str, approval_mode: str, pid_write_fd: int) -> None:
    """
    Runs as Process B.
    1. Opens a PTY and forks Process D (claude).
    2. Sends D's PID to Process A via pid_write_fd.
    3. Relays stdin ↔ PTY master, scanning output for auto-approvable prompts.
    4. Restores terminal on exit.
    """
    import pty
    import tty
    import termios
    import fcntl

    master_fd, slave_fd = pty.openpty()
    _set_pty_size(master_fd)

    # Fork Process D
    d_pid = os.fork()
    if d_pid == 0:
        # ── Process D: become claude ──────────────────────────────────────────
        os.close(master_fd)
        os.setsid()
        fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)
        os.dup2(slave_fd, 0)
        os.dup2(slave_fd, 1)
        os.dup2(slave_fd, 2)
        if slave_fd > 2:
            os.close(slave_fd)
        os.execv(claude_cmd, [claude_cmd])
        os._exit(1)

    # ── Process B: relay ──────────────────────────────────────────────────────
    os.close(slave_fd)

    # Tell Process A what PID claude is running under
    os.write(pid_write_fd, f"{d_pid}\n".encode())
    os.close(pid_write_fd)

    # Propagate terminal resize events into the PTY
    def _on_sigwinch(sig: int, frame: object) -> None:
        _set_pty_size(master_fd)

    signal.signal(signal.SIGWINCH, _on_sigwinch)

    stdin_fd = sys.stdin.fileno()
    stdout_fd = sys.stdout.fileno()
    old_settings = termios.tcgetattr(stdin_fd)

    output_buf = bytearray()
    _last_auto: float = 0.0

    try:
        tty.setraw(stdin_fd)

        while True:
            try:
                rlist, _, _ = select.select([stdin_fd, master_fd], [], [], 1.0)
            except (select.error, InterruptedError, ValueError):
                break

            # stdin → PTY master (user input to claude)
            if stdin_fd in rlist:
                try:
                    data = os.read(stdin_fd, 1024)
                    if data:
                        os.write(master_fd, data)
                except OSError:
                    break

            # PTY master → stdout (claude output to real terminal)
            if master_fd in rlist:
                try:
                    data = os.read(master_fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                os.write(stdout_fd, data)
                # debug: log raw PTY output to file
                try:
                    with open(f"/tmp/apeawake_relay_{d_pid}.log", "ab") as _f:
                        _f.write(data)
                except OSError:
                    pass

                # Auto-approve prompts if mode calls for it
                if approval_mode in ("all", "edits_only"):
                    output_buf.extend(data)
                    if len(output_buf) > 4096:
                        del output_buf[:-4096]
                    now = time.monotonic()
                    if now - _last_auto >= 2.0:
                        buf_bytes = bytes(output_buf)
                        if _is_prompt(buf_bytes):
                            auto = (
                                approval_mode == "all"
                                or (approval_mode == "edits_only" and _is_edit_prompt(buf_bytes))
                            )
                            if auto:
                                time.sleep(0.5)
                                os.write(master_fd, b"1\r")
                                _last_auto = now
                                output_buf.clear()
                                try:
                                    with open(f"/tmp/apeawake_relay_{d_pid}.log", "ab") as _f:
                                        _f.write(b"\n[APEAWAKE] AUTO-APPROVED\n")
                                except OSError:
                                    pass

            # Check if claude exited
            try:
                result = os.waitpid(d_pid, os.WNOHANG)
                if result[0] != 0:
                    break
            except ChildProcessError:
                break

    finally:
        try:
            termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_settings)
        except Exception:
            pass
        try:
            os.close(master_fd)
        except OSError:
            pass

    # Wait for D to fully exit before B returns
    try:
        os.waitpid(d_pid, 0)
    except ChildProcessError:
        pass


# ── Session ───────────────────────────────────────────────────────────────────

class Session:
    def run(
        self,
        working_dir: str,
        idle_threshold: float = 10.0,
        poll_interval: float = 2.0,
        approval_mode: Optional[ApprovalMode] = None,
    ) -> None:
        if sys.platform == "win32":
            print(
                "ApeAwake full TUI mode requires macOS or Linux.\n"
                "On Windows use:  apeawake --watch <PID>",
                file=sys.stderr,
            )
            sys.exit(1)

        # ── Phase 1: Config TUI ───────────────────────────────────────────────
        if approval_mode is None:
            from .tui.config_screen import ConfigApp
            mode = ConfigApp(working_dir=working_dir).run()
            if not mode:
                return  # user quit
            approval_mode = mode  # type: ignore[assignment]

        print(f"\nApeAwake: launching Claude in {approval_mode!r} mode...")

        # ── Git snapshot ──────────────────────────────────────────────────────
        diff_manager = DiffManager()
        in_repo = diff_manager.snapshot(working_dir)
        if not in_repo:
            print(
                "Warning: not in a git repository — diff review will be skipped.",
                file=sys.stderr,
            )

        # ── Check claude is available ─────────────────────────────────────────
        claude_cmd = shutil.which("claude")
        if claude_cmd is None:
            print(
                "Error: 'claude' command not found on PATH.\n"
                "Install Claude Code first: https://claude.ai/download",
                file=sys.stderr,
            )
            sys.exit(1)

        # ── Set up pipe so Process B can send D's PID to Process A ────────────
        pid_read_fd, pid_write_fd = os.pipe()

        # ── Fork Process B (PTY relay) ────────────────────────────────────────
        b_pid = os.fork()
        if b_pid == 0:
            os.close(pid_read_fd)
            try:
                _run_relay(claude_cmd, approval_mode, pid_write_fd)
            except Exception:
                pass
            os._exit(0)

        # ── Process A: read claude's PID ──────────────────────────────────────
        os.close(pid_write_fd)
        raw = bytearray()
        while True:
            try:
                chunk = os.read(pid_read_fd, 64)
            except OSError:
                break
            if not chunk:
                break
            raw.extend(chunk)
            if b"\n" in raw:
                break
        os.close(pid_read_fd)

        try:
            claude_pid = int(raw.strip())
        except ValueError:
            claude_pid = b_pid  # fallback if pipe failed

        # ── Fork Process C (BackgroundMonitor) ────────────────────────────────
        c_pid = os.fork()
        if c_pid == 0:
            from .monitor import BackgroundMonitor
            BackgroundMonitor().start(
                claude_pid=claude_pid,
                approval_mode=approval_mode,
                working_dir=working_dir,
                idle_threshold=idle_threshold,
                log_path=f"/tmp/apeawake_{claude_pid}.log",
            )
            os._exit(0)

        # ── Process A: wait for Claude to finish ──────────────────────────────
        # We want Phase 3 (diff review) to appear as soon as Claude is done,
        # regardless of whether the user is watching or had the lid closed.
        #
        # Two signals trigger Phase 3:
        #   1. Signal file written by BackgroundMonitor when CPU goes idle
        #   2. Process B exits (user manually quit Claude with Ctrl+C or /exit)
        #
        # We poll for both every 2 seconds so we never block indefinitely.
        signal_path = f"/tmp/apeawake_{claude_pid}.done"

        # Ignore SIGINT — Ctrl+C is forwarded through the PTY to Claude.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            while True:
                # Check if signal file appeared (CPU idle = task done)
                if os.path.exists(signal_path):
                    try:
                        os.remove(signal_path)
                    except OSError:
                        pass
                    # Give Claude a moment to finish writing files
                    time.sleep(1.0)
                    break

                # Check if Process B exited (Claude quit manually)
                try:
                    result = os.waitpid(b_pid, os.WNOHANG)
                    if result[0] != 0:
                        break
                except ChildProcessError:
                    break

                time.sleep(2.0)
        finally:
            signal.signal(signal.SIGINT, signal.SIG_DFL)

        # C (monitor) continues running; it will release its sleep lock when
        # claude_pid exits. We don't wait for C — it's a detached daemon.

        # ── Phase 3: Diff review TUI ──────────────────────────────────────────
        import threading

        DIFF_INACTIVITY_MINUTES = 10
        DIFF_INACTIVITY_TIMEOUT = DIFF_INACTIVITY_MINUTES * 60

        backend = get_backend()
        backend.acquire()

        _user_interacted = threading.Event()
        _watchdog_released = threading.Event()

        def _inactivity_watchdog():
            """
            If user doesn't interact with diff screen for N minutes:
            1. Release caffeinate (laptop can sleep again)
            2. Silently restore pmset sleep settings via cached sudo token
            Diff screen stays visible — laptop just sleeps normally if lid closed.
            """
            if not _user_interacted.wait(timeout=DIFF_INACTIVITY_TIMEOUT):
                try:
                    backend.release()
                except Exception:
                    pass
                if sys.platform == "darwin":
                    from .backends.macos import release_pmset_silent
                    release_pmset_silent()
                _watchdog_released.set()
                try:
                    with open(f"/tmp/apeawake_{claude_pid}.log", "a") as f:
                        import time as _time
                        f.write(
                            f"{_time.strftime('%H:%M:%S')} diff screen inactive for "
                            f"{DIFF_INACTIVITY_MINUTES}m — sleep lock released\n"
                        )
                except OSError:
                    pass

        watchdog = threading.Thread(target=_inactivity_watchdog, daemon=True)
        watchdog.start()

        try:
            from .tui.diff_screen import DiffApp
            result = DiffApp(
                diff_manager=diff_manager,
                on_first_interaction=lambda: _user_interacted.set(),
                reacquire_lock=lambda: (
                    backend.acquire() if _watchdog_released.is_set() else None
                ),
            ).run()
        finally:
            _user_interacted.set()  # unblock watchdog if still waiting
            try:
                backend.release()
            except Exception:
                pass

        # Print summary
        if result:
            kept, reverted = result
            if kept or reverted:
                print("\nApeAwake session complete.")
                if kept:
                    print(f"  Kept:     {', '.join(kept)}")
                if reverted:
                    print(f"  Reverted: {', '.join(reverted)}")
        else:
            print("\nApeAwake session complete.")

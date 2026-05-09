import argparse
import os
import sys

DESCRIPTION = """
ApeAwake — intelligent wrapper for Claude Code.

MODES:
  TUI mode    apeawake                   (default — config TUI → Claude → diff review)
  Auto mode   apeawake --mode all        (skip config TUI, approve everything)
  Watch mode  apeawake --watch <PID>     (legacy headless — monitor any process by PID)
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="apeawake",
        description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--mode", "-m",
        choices=["all", "edits", "ask"],
        default=None,
        help="Skip the config TUI and use this approval mode directly.",
    )
    parser.add_argument(
        "--idle",
        metavar="SECONDS",
        type=float,
        default=60.0,
        help="CPU-idle seconds before declaring Claude done. Default: 60.",
    )
    parser.add_argument(
        "--watch", "-w",
        metavar="PID",
        type=int,
        default=None,
        help="(Legacy) watch an already-running process by PID.",
    )
    parser.add_argument(
        "--interval", "-i",
        metavar="SECONDS",
        type=float,
        default=2.0,
        help="Poll interval in seconds. Default: 2.",
    )
    return parser


def _run_watch_mode(pid: int, poll_interval: float) -> None:
    """Legacy headless watch mode: hold sleep lock until PID exits."""
    import time
    from .backends import get_backend
    from .watcher import watch_pid, pid_is_alive

    def _fmt(seconds: float) -> str:
        seconds = int(seconds)
        h, rem = divmod(seconds, 3600)
        m, s = divmod(rem, 60)
        if h:
            return f"{h}h {m}m {s}s"
        if m:
            return f"{m}m {s}s"
        return f"{s}s"

    backend = get_backend()

    if not pid_is_alive(pid):
        print(f"No process found with PID {pid}.", file=sys.stderr)
        sys.exit(1)

    print(f"ApeAwake — watch mode")
    print(f"  Backend : {backend.name()}")
    print(f"  Watching: PID {pid}\n")

    backend.acquire()
    print(f"Sleep lock acquired. Close the lid freely.\n")

    start = time.monotonic()

    def on_exit() -> None:
        elapsed = _fmt(time.monotonic() - start)
        print(f"\nPID {pid} finished after {elapsed}. Sleep lock released.")
        backend.release()

    watch_pid(pid, poll_interval=poll_interval, on_exit=on_exit)


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    # ── Legacy watch mode ─────────────────────────────────────────────────────
    if args.watch is not None:
        _run_watch_mode(pid=args.watch, poll_interval=args.interval)
        return

    # ── Full TUI / session mode ───────────────────────────────────────────────
    mode_map = {"all": "all", "edits": "edits_only", "ask": "ask"}
    approval_mode = mode_map.get(args.mode) if args.mode else None

    # Apply pmset BEFORE any TUI starts so sudo prompt gets a real terminal
    if sys.platform == "darwin":
        from .backends.macos import apply_pmset_now, restore_pmset_now
        apply_pmset_now()
    else:
        restore_pmset_now = lambda: None  # no-op on non-mac

    try:
        from .session import Session
        Session().run(
            working_dir=os.getcwd(),
            idle_threshold=args.idle,
            poll_interval=args.interval,
            approval_mode=approval_mode,  # type: ignore[arg-type]
        )
    finally:
        # Restore pmset AFTER all TUIs exit so sudo prompt gets a real terminal
        if sys.platform == "darwin":
            restore_pmset_now()


if __name__ == "__main__":
    main()

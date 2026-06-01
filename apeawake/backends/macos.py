import os
import subprocess
from typing import Optional
from .base import SleepBackend


# Settings to apply at session start, restore at session end
_PMSET_BATTERY_SETTINGS = [
    ("-a", "powernap",      "1"),
    ("-a", "tcpkeepalive",  "1"),
    ("-a", "sleep",         "0"),
    ("-a", "disksleep",     "0"),
    ("-a", "hibernatemode", "0"),
    ("-a", "standby",       "0"),
    ("-a", "autopoweroff",  "0"),
    ("-b", "sleep",         "0"),
    ("-b", "disksleep",     "0"),
    ("-b", "standby",       "0"),
    ("-b", "disablesleep",  "1"),  # prevents lid-close sleep on battery
]

# File to persist original values across processes
_PMSET_BACKUP_FILE = "/tmp/apeawake_pmset_backup.txt"


def _pmset_get(key: str) -> Optional[str]:
    try:
        result = subprocess.run(
            ["pmset", "-g", "custom"],
            capture_output=True, text=True, timeout=5,
        )
        for line in result.stdout.splitlines():
            stripped = line.strip()
            if stripped.startswith(key):
                parts = stripped.split()
                if len(parts) >= 2:
                    return parts[-1]
    except Exception:
        pass
    return None


def apply_pmset_now() -> bool:
    """
    Called BEFORE any TUI starts — sudo prompt appears cleanly in terminal.
    Saves originals to a backup file so restore_pmset_now() can read them
    even from a different process.
    Returns True if all settings applied successfully.
    """
    print("\n🦍  ApeAwake needs sudo to keep your network alive with lid closed.")
    print("   Settings will be restored when your session ends.\n")

    # Save originals to backup file — include disablesleep in tracked keys
    seen: set[str] = set()
    backup_lines = []
    for target, key, value in _PMSET_BATTERY_SETTINGS:
        if key not in seen:
            seen.add(key)
            original = _pmset_get(key) or "0"
            backup_lines.append(f"{target} {key} {original}")

    # Ensure disablesleep restore is always 0 (safe default)
    if "disablesleep" not in seen:
        backup_lines.append("-b disablesleep 0")

    try:
        with open(_PMSET_BACKUP_FILE, "w") as f:
            f.write("\n".join(backup_lines))
    except OSError as e:
        print(f"   ⚠  Could not write backup file: {e}")

    # Apply settings — os.system() gives sudo a real TTY for password prompt
    failed = False
    for target, key, value in _PMSET_BATTERY_SETTINGS:
        ret = os.system(f"sudo pmset {target} {key} {value}")
        if ret != 0:
            failed = True

    if not failed:
        print("\n   ✓  Power management configured. Close the lid freely.\n")
        return True
    else:
        print("\n   ⚠  Some settings could not be applied. Lid-close may interrupt Claude on battery.\n")
        return False


def restore_pmset_now() -> None:
    """
    Called AFTER all TUIs exit — restores original pmset values.
    Reads from backup file written by apply_pmset_now().
    """
    try:
        with open(_PMSET_BACKUP_FILE) as f:
            lines = f.read().strip().splitlines()
    except OSError:
        return

    print("\n🦍  Restoring power management settings...")
    for line in lines:
        parts = line.strip().split()
        if len(parts) == 3:
            target, key, value = parts
            os.system(f"sudo pmset {target} {key} {value}")

    try:
        os.remove(_PMSET_BACKUP_FILE)
    except OSError:
        pass

    print("   ✓  Power management restored.\n")


def release_pmset_silent() -> None:
    """
    Silently restore sleep-related pmset settings using cached sudo token.
    Called by the inactivity watchdog when releasing lock mid-session.
    Does not print anything — runs in background.
    """
    # Uses cached sudo token from sudo -v at startup
    sleep_settings = [
        ("-a", "sleep",         "1"),
        ("-a", "disksleep",     "10"),
        ("-a", "hibernatemode", "3"),
        ("-a", "standby",       "1"),
        ("-b", "sleep",         "1"),
        ("-b", "disksleep",     "10"),
        ("-b", "standby",       "1"),
        ("-b", "disablesleep",  "0"),
    ]
    for target, key, value in sleep_settings:
        os.system(f"sudo -n pmset {target} {key} {value} 2>/dev/null")


class MacOSBackend(SleepBackend):
    """
    Prevents sleep on macOS using caffeinate.
    pmset settings are handled separately by apply_pmset_now() / restore_pmset_now()
    which must be called before/after TUI sessions to get a real sudo TTY.
    """

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None

    def acquire(self) -> None:
        if self._proc is not None:
            return
        self._proc = subprocess.Popen(
            ["caffeinate", "-dims", "-s"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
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
        return "caffeinate (macOS)"
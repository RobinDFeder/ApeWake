"""
Per-process CPU usage sampling.

macOS + Linux: `ps -p <pid> -o %cpu=`
Windows:       PowerShell Get-Process
"""

import subprocess
import sys
from typing import Optional


def get_cpu_percent(pid: int) -> Optional[float]:
    """Return CPU usage percent for pid, or None if the process is not found."""
    if sys.platform in ("darwin",) or sys.platform.startswith("linux"):
        try:
            result = subprocess.run(
                ["ps", "-p", str(pid), "-o", "%cpu="],
                capture_output=True,
                text=True,
                timeout=5,
            )
            text = result.stdout.strip()
            if text:
                return float(text)
            return None
        except (subprocess.TimeoutExpired, FileNotFoundError, ValueError):
            return None

    elif sys.platform == "win32":
        try:
            result = subprocess.run(
                [
                    "powershell", "-NoProfile", "-Command",
                    f"(Get-Process -Id {pid} -ErrorAction SilentlyContinue).CPU",
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            text = result.stdout.strip()
            if text:
                return float(text)
            return None
        except Exception:
            return None

    return None


def is_cpu_active(pid: int, threshold: float = 5.0) -> bool:
    """Return True if pid's CPU usage is above threshold percent."""
    pct = get_cpu_percent(pid)
    if pct is None:
        return False
    return pct > threshold

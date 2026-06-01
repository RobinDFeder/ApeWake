"""
Git-based diff tracking for ApeAwake sessions.

Records the HEAD commit before the session starts, then computes a
structured diff of everything that changed (committed or not) afterwards.
All git operations fail gracefully if the directory is not a git repo.
"""

import os
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import List, Optional, Set


@dataclass
class Hunk:
    header: str
    lines: List[str] = field(default_factory=list)


@dataclass
class FileDiff:
    filename: str
    hunks: List[Hunk] = field(default_factory=list)
    additions: int = 0
    deletions: int = 0


class DiffManager:
    def __init__(self) -> None:
        self._cwd: Optional[str] = None
        self._baseline: Optional[str] = None
        self._in_git_repo: bool = True

    def _git(self, *args: str, timeout: int = 15) -> Optional[str]:
        try:
            result = subprocess.run(
                ["git"] + list(args),
                cwd=self._cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            if result.returncode != 0:
                return None
            return result.stdout
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    def _check_repo(self) -> bool:
        out = self._git("rev-parse", "--is-inside-work-tree", timeout=5)
        return out is not None and out.strip() == "true"

    def snapshot(self, working_dir: str) -> bool:
        self._cwd = working_dir
        if not self._check_repo():
            self._in_git_repo = False
            return False
        head = self._git("rev-parse", "HEAD", timeout=5)
        if head:
            self._baseline = head.strip()
        return True

    def get_diff(self) -> List[FileDiff]:
        """
        Return structured diff of everything changed since snapshot().
        Runs git commands in parallel for speed.
        """
        if not self._in_git_repo:
            return []

        # Run all three git queries in parallel
        def _get_tracked() -> Optional[str]:
            if self._baseline:
                return self._git("diff", self._baseline)
            return None

        def _get_staged() -> Optional[str]:
            return self._git("diff", "--cached")

        def _get_untracked() -> Optional[str]:
            return self._git("ls-files", "--others", "--exclude-standard")

        with ThreadPoolExecutor(max_workers=3) as ex:
            f_tracked   = ex.submit(_get_tracked)
            f_staged    = ex.submit(_get_staged)
            f_untracked = ex.submit(_get_untracked)
            tracked_raw   = f_tracked.result()
            staged_raw    = f_staged.result()
            untracked_raw = f_untracked.result()

        results: List[FileDiff] = []
        seen: Set[str] = set()

        # 1. Modified tracked files
        if tracked_raw and tracked_raw.strip():
            for fd in _parse_diff(tracked_raw):
                if fd.filename not in seen:
                    seen.add(fd.filename)
                    results.append(fd)

        # 2. Staged changes
        if staged_raw and staged_raw.strip():
            for fd in _parse_diff(staged_raw):
                if fd.filename not in seen:
                    seen.add(fd.filename)
                    results.append(fd)

        # 3. Untracked new files — read in parallel
        if untracked_raw:
            filepaths = [
                fp.strip() for fp in untracked_raw.strip().splitlines()
                if fp.strip() and fp.strip() not in seen
            ]

            def _read_untracked(filepath: str) -> Optional[FileDiff]:
                try:
                    full_path = os.path.join(self._cwd or ".", filepath)
                    with open(full_path, "r", errors="replace") as fh:
                        lines = fh.readlines()
                    hunk_lines = ["+" + l.rstrip("\n") for l in lines]
                    return FileDiff(
                        filename=filepath,
                        hunks=[Hunk(
                            header=f"@@ -0,0 +1,{len(lines)} @@",
                            lines=hunk_lines,
                        )],
                        additions=len(lines),
                        deletions=0,
                    )
                except OSError:
                    return None

            with ThreadPoolExecutor(max_workers=8) as ex:
                futures = {ex.submit(_read_untracked, fp): fp for fp in filepaths}
                for future in as_completed(futures):
                    fd = future.result()
                    if fd is not None:
                        results.append(fd)
                        seen.add(fd.filename)

        return results

    def revert_file(self, filename: str) -> bool:
        if not self._in_git_repo:
            return False
        untracked = self._git(
            "ls-files", "--others", "--exclude-standard", "--", filename
        )
        if untracked and untracked.strip():
            try:
                full_path = os.path.join(self._cwd or ".", filename)
                os.remove(full_path)
                return True
            except OSError:
                return False
        if self._baseline:
            return self._git("checkout", self._baseline, "--", filename) is not None
        return False

    def revert_all(self) -> bool:
        if not self._in_git_repo:
            return False
        untracked = self._git("ls-files", "--others", "--exclude-standard")
        if untracked:
            for filepath in untracked.strip().splitlines():
                filepath = filepath.strip()
                if not filepath:
                    continue
                try:
                    os.remove(os.path.join(self._cwd or ".", filepath))
                except OSError:
                    pass
        if self._baseline:
            self._git("reset", self._baseline, "--", ".")
            self._git("checkout", "--", ".")
        return True

    def keep_all(self) -> None:
        pass


def _parse_diff(raw: str) -> List[FileDiff]:
    files: List[FileDiff] = []
    current_file: Optional[FileDiff] = None
    current_hunk: Optional[Hunk] = None

    for line in raw.splitlines():
        if line.startswith("diff --git"):
            if current_file is not None:
                if current_hunk is not None:
                    current_file.hunks.append(current_hunk)
                    current_hunk = None
                files.append(current_file)
            current_file = None
        elif line.startswith("+++ b/"):
            current_file = FileDiff(filename=line[6:])
        elif line.startswith("@@ ") and current_file is not None:
            if current_hunk is not None:
                current_file.hunks.append(current_hunk)
            current_hunk = Hunk(header=line)
        elif current_file is not None and current_hunk is not None:
            current_hunk.lines.append(line)
            if line.startswith("+") and not line.startswith("+++"):
                current_file.additions += 1
            elif line.startswith("-") and not line.startswith("---"):
                current_file.deletions += 1

    if current_file is not None:
        if current_hunk is not None:
            current_file.hunks.append(current_hunk)
        files.append(current_file)

    return files

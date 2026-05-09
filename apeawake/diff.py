"""
Git-based diff tracking for ApeAwake sessions.

Records the HEAD commit before the session starts, then computes a
structured diff of everything that changed (committed or not) afterwards.
All git operations fail gracefully if the directory is not a git repo.
"""

import subprocess
from dataclasses import dataclass, field
from typing import List, Optional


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

    # ── internal ──────────────────────────────────────────────────────────────

    def _git(self, *args: str) -> Optional[str]:
        try:
            result = subprocess.run(
                ["git"] + list(args),
                cwd=self._cwd,
                capture_output=True,
                text=True,
                timeout=15,
            )
            if result.returncode != 0:
                return None
            return result.stdout
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    def _check_repo(self) -> bool:
        out = self._git("rev-parse", "--is-inside-work-tree")
        return out is not None and out.strip() == "true"

    # ── public API ────────────────────────────────────────────────────────────

    def snapshot(self, working_dir: str) -> bool:
        """
        Record current HEAD as the baseline for later diffing.
        Returns False if not in a git repo.
        """
        self._cwd = working_dir
        if not self._check_repo():
            self._in_git_repo = False
            return False
        head = self._git("rev-parse", "HEAD")
        if head:
            self._baseline = head.strip()
        return True

    def get_diff(self) -> List[FileDiff]:
        """
        Return a structured diff of everything that changed since snapshot().
        Covers:
          - Modified tracked files (committed or not)
          - Staged changes
          - New untracked files (Claude creates files without committing)
        Returns an empty list if not in a git repo or nothing changed.
        """
        if not self._in_git_repo:
            return []

        results: List[FileDiff] = []

        # 1. Diff of modified tracked files against baseline
        if self._baseline:
            raw = self._git("diff", self._baseline)
            if raw and raw.strip():
                results.extend(_parse_diff(raw))

        # 2. Staged changes not yet in a commit
        staged = self._git("diff", "--cached")
        if staged and staged.strip():
            for fd in _parse_diff(staged):
                if not any(f.filename == fd.filename for f in results):
                    results.append(fd)

        # 3. Untracked new files — Claude creates these without committing
        untracked = self._git("ls-files", "--others", "--exclude-standard")
        if untracked:
            for filepath in untracked.strip().splitlines():
                filepath = filepath.strip()
                if not filepath:
                    continue
                # Already captured above?
                if any(f.filename == filepath for f in results):
                    continue
                # Read the file content and build a synthetic FileDiff
                try:
                    import os
                    full_path = os.path.join(self._cwd or ".", filepath)
                    with open(full_path, "r", errors="replace") as fh:
                        lines = fh.readlines()
                    hunk_lines = ["+" + l.rstrip("\n") for l in lines]
                    hunk = Hunk(
                        header=f"@@ -0,0 +1,{len(lines)} @@",
                        lines=hunk_lines,
                    )
                    fd = FileDiff(
                        filename=filepath,
                        hunks=[hunk],
                        additions=len(lines),
                        deletions=0,
                    )
                    results.append(fd)
                except OSError:
                    pass

        return results

    def revert_file(self, filename: str) -> bool:
        """Revert or delete a single file to the snapshot baseline."""
        if not self._in_git_repo:
            return False
        import os
        # Check if file is untracked (new file created by Claude)
        untracked = self._git("ls-files", "--others", "--exclude-standard", "--", filename)
        if untracked and untracked.strip():
            # New file — just delete it
            try:
                full_path = os.path.join(self._cwd or ".", filename)
                os.remove(full_path)
                return True
            except OSError:
                return False
        # Tracked file — restore to baseline
        if self._baseline:
            return self._git("checkout", self._baseline, "--", filename) is not None
        return False

    def revert_all(self) -> bool:
        """Revert all changes and delete all new files created since snapshot."""
        if not self._in_git_repo:
            return False
        import os
        # Delete untracked files
        untracked = self._git("ls-files", "--others", "--exclude-standard")
        if untracked:
            for filepath in untracked.strip().splitlines():
                filepath = filepath.strip()
                if not filepath:
                    continue
                try:
                    full_path = os.path.join(self._cwd or ".", filepath)
                    os.remove(full_path)
                except OSError:
                    pass
        # Restore tracked files to baseline
        if self._baseline:
            self._git("reset", self._baseline, "--", ".")
            self._git("checkout", "--", ".")
        return True

    def keep_all(self) -> None:
        """Keep all changes as-is (no-op — working tree stays unchanged)."""
        pass


# ── diff parser ───────────────────────────────────────────────────────────────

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

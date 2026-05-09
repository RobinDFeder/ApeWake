"""
Phase 1 TUI — approval mode selection.

Run with ConfigApp(working_dir=...).run(), which returns the chosen
ApprovalMode string ("all" | "edits_only" | "ask") or None if the
user quit.
"""

from __future__ import annotations

import subprocess
from typing import Optional

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Button, Footer, Header, Label, Static


def _git_status(working_dir: str) -> str:
    def _run(*args: str) -> Optional[str]:
        try:
            r = subprocess.run(
                ["git"] + list(args),
                cwd=working_dir,
                capture_output=True,
                text=True,
                timeout=5,
            )
            return r.stdout.strip() if r.returncode == 0 else None
        except Exception:
            return None

    branch = _run("rev-parse", "--abbrev-ref", "HEAD")
    if branch is None:
        return "[dim]Not a git repository — diff review will be skipped.[/dim]"

    dirty_files = _run("status", "--porcelain")
    dirty_str = (
        "[yellow](dirty)[/yellow]" if dirty_files else "[green](clean)[/green]"
    )
    return f"Branch: [bold]{branch}[/bold]  {dirty_str}"


class ConfigApp(App[Optional[str]]):
    CSS = """
    Screen {
        align: center middle;
    }
    #container {
        width: 64;
        height: auto;
        padding: 2 3;
        border: solid $primary;
        background: $surface;
    }
    #logo {
        text-align: center;
        color: $accent;
        margin-bottom: 1;
    }
    #subtitle {
        text-align: center;
        color: $text-muted;
        margin-bottom: 2;
    }
    #mode-label {
        margin-bottom: 1;
    }
    Button {
        width: 100%;
        margin-bottom: 1;
    }
    #git-info {
        margin-top: 2;
        color: $text-muted;
    }
    #workdir {
        margin-top: 1;
        color: $text-muted;
    }
    """

    BINDINGS = [Binding("q", "quit_app", "Quit")]

    def __init__(self, working_dir: str) -> None:
        super().__init__()
        self._working_dir = working_dir
        self._git_info = _git_status(working_dir)

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        yield Vertical(
            Label(
                "[bold]  ApeAwake[/bold]",
                id="logo",
            ),
            Label(
                "Intelligent wrapper for Claude Code",
                id="subtitle",
            ),
            Label("[bold]Choose an approval mode:[/bold]", id="mode-label"),
            Button(
                "Approve All\n[dim]Auto-answer every Claude permission prompt with yes[/dim]",
                id="btn-all",
                variant="success",
            ),
            Button(
                "Approve Edits Only\n[dim]Auto-approve file edits; pause on shell commands[/dim]",
                id="btn-edits",
            ),
            Button(
                "Ask Me Each Time\n[dim]Never auto-approve; you handle every prompt[/dim]",
                id="btn-ask",
                variant="warning",
            ),
            Static(self._git_info, id="git-info"),
            Static(f"[dim]{self._working_dir}[/dim]", id="workdir"),
            id="container",
        )
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        mode_map = {
            "btn-all": "all",
            "btn-edits": "edits_only",
            "btn-ask": "ask",
        }
        mode = mode_map.get(event.button.id or "")
        if mode:
            self.exit(mode)

    def action_quit_app(self) -> None:
        self.exit(None)

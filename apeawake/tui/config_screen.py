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
from textual.widgets import Button, Label, Static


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
        background: $background;
    }
    #container {
        width: 60;
        height: auto;
        padding: 2 4;
        border: round $primary;
        background: $surface;
    }
    #logo {
        text-align: center;
        color: $accent;
        margin-bottom: 0;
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
    Button:focus > .button--label {
        text-style: none;
        background: transparent;
    }
    Button:focus {
        text-style: none;
    }
    #btn-all:focus {
        background: $success 30%;
        border: tall $success;
    }
    #btn-edits:focus {
        background: $panel 50%;
        border: tall $primary;
    }
    #btn-ask:focus {
        background: $warning 30%;
        border: tall $warning;
    }
    #git-info {
        margin-top: 2;
        border-top: solid $panel;
        padding-top: 1;
        color: $text-muted;
    }
    #workdir {
        color: $text-muted;
    }
    #quit-hint {
        text-align: right;
        color: $text-muted;
        margin-top: 1;
    }
    """

    BINDINGS = [Binding("q", "quit_app", "Quit")]

    def __init__(self, working_dir: str) -> None:
        super().__init__()
        self._working_dir = working_dir
        self._git_info = _git_status(working_dir)

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label("[bold]ApeAwake[/bold]", id="logo"),
            Label("Intelligent wrapper for Claude Code", id="subtitle"),
            Label("[bold]Choose an approval mode[/bold]", id="mode-label"),
            Button(
                "Approve All\nAuto-answer every Claude permission prompt with yes",
                id="btn-all",
                variant="success",
            ),
            Button(
                "Approve Edits Only\nAuto-approve file edits; pause on shell commands",
                id="btn-edits",
            ),
            Button(
                "Ask Me Each Time\nNever auto-approve; you handle every prompt",
                id="btn-ask",
                variant="warning",
            ),
            Static(self._git_info, id="git-info"),
            Static(f"[dim]{self._working_dir}[/dim]", id="workdir"),
            Static("[dim]q · quit[/dim]", id="quit-hint"),
            id="container",
        )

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

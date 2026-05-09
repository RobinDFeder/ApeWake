"""
Phase 3 TUI — PR-style diff review.

Run with DiffApp(diff_manager=...).run().
Returns (kept: list[str], reverted: list[str]).
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from rich.markup import escape
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, ScrollableContainer, Vertical
from textual.widgets import Footer, Header, Label, ListItem, ListView, Static
from textual import on

from ..diff import DiffManager, FileDiff

_STATUS_ICON = {
    "pending": "[yellow]○[/yellow]",
    "keep":    "[green]✓[/green]",
    "revert":  "[red]✗[/red]",
}


def _format_list_item(fd: FileDiff, status: str) -> str:
    icon = _STATUS_ICON.get(status, "○")
    fname = escape(fd.filename)
    if len(fd.filename) > 22:
        fname = "…" + escape(fd.filename[-21:])
    return f"{icon} {fname}\n  [green]+{fd.additions}[/green] [red]-{fd.deletions}[/red]"


def _render_file_diff(fd: FileDiff) -> str:
    lines: List[str] = [
        f"[bold cyan]{escape(fd.filename)}[/bold cyan]  "
        f"[green]+{fd.additions}[/green] [red]-{fd.deletions}[/red]\n"
    ]
    for hunk in fd.hunks:
        lines.append(f"[bold cyan]{escape(hunk.header)}[/bold cyan]")
        for raw in hunk.lines:
            safe = escape(raw)
            if raw.startswith("+"):
                lines.append(f"[green]{safe}[/green]")
            elif raw.startswith("-"):
                lines.append(f"[red]{safe}[/red]")
            else:
                lines.append(f"[dim]{safe}[/dim]")
    return "\n".join(lines)


class DiffApp(App[Tuple[List[str], List[str]]]):
    CSS = """
    #header-bar {
        height: 2;
        padding: 0 2;
        background: $surface;
        color: $text;
    }
    #main-pane {
        height: 1fr;
    }
    #file-list {
        width: 30;
        border-right: solid $primary;
    }
    #diff-scroll {
        width: 1fr;
        padding: 0 1;
    }
    #bottom-bar {
        height: 1;
        padding: 0 1;
        background: $panel;
        color: $text-muted;
    }
    """

    BINDINGS = [
        Binding("k", "keep_file",    "Keep",        show=True),
        Binding("r", "revert_file",  "Revert",      show=True),
        Binding("a", "keep_all",     "Keep All",    show=True),
        Binding("d", "discard_all",  "Discard All", show=True),
        Binding("q", "quit_app",     "Quit",        show=True),
    ]

    def __init__(self, diff_manager: DiffManager) -> None:
        super().__init__()
        self._dm = diff_manager
        self._diffs: List[FileDiff] = []
        self._decisions: Dict[str, str] = {}
        self._selected: int = 0

    # ── layout ────────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        yield Static("", id="header-bar")
        yield Horizontal(
            ListView(id="file-list"),
            ScrollableContainer(Static("", id="diff-content"), id="diff-scroll"),
            id="main-pane",
        )
        yield Static(
            "[bold][K][/bold] Keep  "
            "[bold][R][/bold] Revert  "
            "[bold][A][/bold] Keep All  "
            "[bold][D][/bold] Discard All  "
            "[bold][Q][/bold] Quit",
            id="bottom-bar",
        )
        yield Footer()

    def on_mount(self) -> None:
        self._diffs = self._dm.get_diff()

        if not self._diffs:
            self.query_one("#header-bar", Static).update(
                "[bold yellow]No changes to review.[/bold yellow]"
            )
            self.query_one("#diff-content", Static).update(
                "Claude made no detectable changes,\n"
                "or this directory is not a git repository.\n\n"
                "Press [bold]Q[/bold] to exit."
            )
            return

        self._decisions = {d.filename: "pending" for d in self._diffs}
        total_add = sum(d.additions for d in self._diffs)
        total_del = sum(d.deletions for d in self._diffs)
        self.query_one("#header-bar", Static).update(
            f"[bold]ApeAwake — Review Changes[/bold]  "
            f"{len(self._diffs)} file(s) changed  "
            f"[green]+{total_add}[/green] [red]-{total_del}[/red]"
        )

        lv = self.query_one("#file-list", ListView)
        for fd in self._diffs:
            lv.append(ListItem(Label(_format_list_item(fd, "pending"), markup=True)))

        self._show_diff(0)

    # ── list navigation ───────────────────────────────────────────────────────

    @on(ListView.Highlighted)
    def _on_list_highlighted(self, event: ListView.Highlighted) -> None:
        if event.item is None:
            return
        lv = self.query_one("#file-list", ListView)
        items = list(lv.query(ListItem))
        try:
            idx = items.index(event.item)
            self._selected = idx
            self._show_diff(idx)
        except ValueError:
            pass

    def _show_diff(self, index: int) -> None:
        if not self._diffs or index >= len(self._diffs):
            return
        self.query_one("#diff-content", Static).update(
            _render_file_diff(self._diffs[index])
        )
        self.query_one("#diff-scroll", ScrollableContainer).scroll_home(animate=False)

    def _update_list_item(self, index: int) -> None:
        lv = self.query_one("#file-list", ListView)
        items = list(lv.query(ListItem))
        if index < len(items):
            fd = self._diffs[index]
            status = self._decisions.get(fd.filename, "pending")
            items[index].query_one(Label).update(
                _format_list_item(fd, status)
            )

    def _advance(self, from_index: int) -> None:
        lv = self.query_one("#file-list", ListView)
        next_idx = from_index + 1
        if next_idx < len(self._diffs):
            lv.index = next_idx

    # ── actions ───────────────────────────────────────────────────────────────

    def action_keep_file(self) -> None:
        if not self._diffs:
            return
        idx = self._selected
        if idx < len(self._diffs):
            self._decisions[self._diffs[idx].filename] = "keep"
            self._update_list_item(idx)
            self._advance(idx)

    def action_revert_file(self) -> None:
        if not self._diffs:
            return
        idx = self._selected
        if idx < len(self._diffs):
            fname = self._diffs[idx].filename
            self._decisions[fname] = "revert"
            self._dm.revert_file(fname)
            self._update_list_item(idx)
            self._advance(idx)

    def action_keep_all(self) -> None:
        for fd in self._diffs:
            self._decisions[fd.filename] = "keep"
        self._dm.keep_all()
        for i in range(len(self._diffs)):
            self._update_list_item(i)
        self._finish()

    def action_discard_all(self) -> None:
        for fd in self._diffs:
            self._decisions[fd.filename] = "revert"
        self._dm.revert_all()
        for i in range(len(self._diffs)):
            self._update_list_item(i)
        self._finish()

    def action_quit_app(self) -> None:
        self._finish()

    def _finish(self) -> None:
        kept = [f for f, d in self._decisions.items() if d == "keep"]
        reverted = [f for f, d in self._decisions.items() if d == "revert"]
        self.exit((kept, reverted))

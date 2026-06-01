"""
Phase 3 TUI — PR-style diff review.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional, Tuple

from rich.markup import escape
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, ScrollableContainer
from textual.widgets import Footer, Header, Label, ListItem, ListView, Static
from textual import on, work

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
    """Pre-render a FileDiff to a Rich markup string."""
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
    #loading {
        text-align: center;
        color: $text-muted;
        padding: 2;
    }
    """

    BINDINGS = [
        Binding("k", "keep_file",   "Keep",        show=True),
        Binding("r", "revert_file", "Revert",      show=True),
        Binding("a", "keep_all",    "Keep All",    show=True),
        Binding("d", "discard_all", "Discard All", show=True),
        Binding("q", "quit_app",    "Quit",        show=True),
    ]

    def __init__(
        self,
        diff_manager: DiffManager,
        on_first_interaction: Optional[Callable[[], None]] = None,
        reacquire_lock: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__()
        self._dm = diff_manager
        self._diffs: List[FileDiff] = []
        self._rendered: Dict[str, str] = {}   # filename → pre-rendered markup
        self._decisions: Dict[str, str] = {}
        self._items: List[ListItem] = []      # cached DOM refs — no re-query
        self._selected: int = 0
        self._on_first_interaction = on_first_interaction
        self._reacquire_lock = reacquire_lock
        self._interacted = False
        self._loaded = False

    # ── interaction tracking ──────────────────────────────────────────────────

    def _handle_interaction(self) -> None:
        if not self._interacted:
            self._interacted = True
            if self._on_first_interaction:
                self._on_first_interaction()
            if self._reacquire_lock:
                self._reacquire_lock()

    # ── layout ────────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        yield Static("", id="header-bar")
        yield Horizontal(
            ListView(id="file-list"),
            ScrollableContainer(
                Static("[dim]Loading changes...[/dim]", id="diff-content"),
                id="diff-scroll",
            ),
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
        self.query_one("#header-bar", Static).update(
            "[dim]Loading changes...[/dim]"
        )
        self._load_diffs()

    @work(thread=True)
    def _load_diffs(self) -> None:
        """Run git commands in a background thread — never blocks the UI."""
        diffs = self._dm.get_diff()
        # Pre-render all diff strings while still in background thread
        rendered = {fd.filename: _render_file_diff(fd) for fd in diffs}
        # Post results back to the main thread
        self.app.call_from_thread(self._on_diffs_loaded, diffs, rendered)

    def _on_diffs_loaded(
        self,
        diffs: List[FileDiff],
        rendered: Dict[str, str],
    ) -> None:
        """Called on main thread once background loading is complete."""
        self._diffs = diffs
        self._rendered = rendered
        self._loaded = True

        if not diffs:
            self.query_one("#header-bar", Static).update(
                "[bold yellow]No changes to review.[/bold yellow]"
            )
            self.query_one("#diff-content", Static).update(
                "Claude made no detectable changes,\n"
                "or this directory is not a git repository.\n\n"
                "Press [bold]Q[/bold] to exit."
            )
            return

        self._decisions = {d.filename: "pending" for d in diffs}
        total_add = sum(d.additions for d in diffs)
        total_del = sum(d.deletions for d in diffs)
        self.query_one("#header-bar", Static).update(
            f"[bold]ApeAwake — Review Changes[/bold]  "
            f"{len(diffs)} file(s)  "
            f"[green]+{total_add}[/green] [red]-{total_del}[/red]"
        )

        lv = self.query_one("#file-list", ListView)
        self._items = []
        for fd in diffs:
            item = ListItem(Label(_format_list_item(fd, "pending"), markup=True))
            self._items.append(item)
            lv.append(item)

        self._show_diff(0)

    # ── navigation ────────────────────────────────────────────────────────────

    @on(ListView.Highlighted)
    def _on_list_highlighted(self, event: ListView.Highlighted) -> None:
        if event.item is None or not self._loaded:
            return
        try:
            idx = self._items.index(event.item)  # O(n) but cached list, no DOM query
            self._selected = idx
            self._show_diff(idx)
            self._handle_interaction()
        except ValueError:
            pass

    def _show_diff(self, index: int) -> None:
        if not self._diffs or index >= len(self._diffs):
            return
        # O(1) dict lookup — pre-rendered at load time
        markup = self._rendered.get(self._diffs[index].filename, "")
        self.query_one("#diff-content", Static).update(markup)
        self.query_one("#diff-scroll", ScrollableContainer).scroll_home(animate=False)

    def _update_list_item(self, index: int) -> None:
        if index >= len(self._items):
            return
        fd = self._diffs[index]
        status = self._decisions.get(fd.filename, "pending")
        # Direct reference — no DOM query
        self._items[index].query_one(Label).update(
            _format_list_item(fd, status)
        )

    def _advance(self, from_index: int) -> None:
        next_idx = from_index + 1
        if next_idx < len(self._diffs):
            self.query_one("#file-list", ListView).index = next_idx

    # ── actions ───────────────────────────────────────────────────────────────

    def action_keep_file(self) -> None:
        self._handle_interaction()
        if not self._loaded or not self._diffs:
            return
        idx = self._selected
        if idx < len(self._diffs):
            self._decisions[self._diffs[idx].filename] = "keep"
            self._update_list_item(idx)
            self._advance(idx)

    def action_revert_file(self) -> None:
        self._handle_interaction()
        if not self._loaded or not self._diffs:
            return
        idx = self._selected
        if idx < len(self._diffs):
            fname = self._diffs[idx].filename
            self._decisions[fname] = "revert"
            self._dm.revert_file(fname)
            self._update_list_item(idx)
            self._advance(idx)

    def action_keep_all(self) -> None:
        self._handle_interaction()
        if not self._loaded:
            return
        for fd in self._diffs:
            self._decisions[fd.filename] = "keep"
        self._dm.keep_all()
        for i in range(len(self._diffs)):
            self._update_list_item(i)
        self._finish()

    def action_discard_all(self) -> None:
        self._handle_interaction()
        if not self._loaded:
            return
        for fd in self._diffs:
            self._decisions[fd.filename] = "revert"
        self._dm.revert_all()
        for i in range(len(self._diffs)):
            self._update_list_item(i)
        self._finish()

    def action_quit_app(self) -> None:
        self._handle_interaction()
        self._finish()

    def _finish(self) -> None:
        kept = [f for f, d in self._decisions.items() if d == "keep"]
        reverted = [f for f, d in self._decisions.items() if d == "revert"]
        self.exit((kept, reverted))

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button
from textual.widgets import DataTable
from textual.widgets import Input
from textual.widgets import Label
from textual.widgets import Static


class ChannelListScreen(ModalScreen[str | None]):
    """Lazy-loaded filterable server channel browser populated via /LIST."""

    PAGE_SIZE = 100
    BINDINGS = [Binding("escape", "cancel", "Close")]

    def __init__(
        self,
        entries: list[tuple[str, str, str]] | None = None,
        filter_text: str = "",
        *,
        loading: bool | None = None,
    ) -> None:
        super().__init__()
        self._entries: list[tuple[str, str, str]] = list(entries or [])
        self._initial_filter = filter_text
        self._loading = (not bool(self._entries)) if loading is None else bool(loading)
        self._visible_limit = self.PAGE_SIZE
        self._rendered_rows: list[tuple[str, str, str]] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="channel-list-dialog"):
            yield Label("Browse Channels", id="channel-list-title", markup=False)
            yield Input(
                value=self._initial_filter,
                placeholder="Filter channels (Enter queries server)…",
                id="channel-list-filter",
            )
            yield Static(
                "Loading channel list…" if self._loading else "",
                id="channel-list-status",
                markup=False,
            )
            yield DataTable(id="channel-list-table", cursor_type="row")
            with Horizontal(id="channel-list-actions"):
                yield Button("Join", id="join-channel", variant="primary")
                yield Button("Load more", id="load-more-channels", disabled=True)
                yield Button("Search / Refresh", id="refresh-channel-list")
                yield Button("Close", id="close-channel-list")

    def on_mount(self) -> None:
        table = self.query_one("#channel-list-table", DataTable)
        table.add_columns("Channel", "Users", "Topic")
        self._render_rows(reset_table=True)
        self.query_one("#channel-list-filter", Input).focus()

    def set_entries(
        self, entries: list[tuple[str, str, str]], *, loading: bool = False
    ) -> None:
        """Replace cached channel entries and incrementally update the visible page."""
        self._entries = list(entries)
        self._loading = loading
        matches = self._filtered_entries()
        # Avoid clearing and re-adding visible rows mid-stream once the current page is full.
        if (
            loading
            and len(self._rendered_rows) >= min(self._visible_limit, len(matches))
            and self._rendered_rows
        ):
            self._update_status_and_more_button(len(matches))
            return
        self._render_rows(reset_table=not loading or not self._rendered_rows)

    def _filtered_entries(self) -> list[tuple[str, str, str]]:
        needle = self.query_one("#channel-list-filter", Input).value.strip().casefold()
        if not needle:
            return self._entries
        return [
            entry
            for entry in self._entries
            if needle in entry[0].casefold() or needle in entry[2].casefold()
        ]

    def _update_status_and_more_button(self, total_matches: int) -> None:
        status = self.query_one("#channel-list-status", Static)
        load_more = self.query_one("#load-more-channels", Button)
        shown = len(self._rendered_rows)
        has_more = total_matches > shown
        load_more.disabled = not has_more

        if self._loading and total_matches == 0:
            status.update("Loading channel list…")
        elif total_matches == 0:
            status.update("No matching channels.")
        elif self._loading:
            status.update(f"Showing {shown} of {total_matches} channels (loading…)")
        elif has_more:
            status.update(f"Showing {shown} of {total_matches} channels")
        else:
            status.update(f"{total_matches} channels")

    def _render_rows(self, *, reset_table: bool = True) -> None:
        table = self.query_one("#channel-list-table", DataTable)
        matches = self._filtered_entries()
        page = matches[: self._visible_limit]
        if reset_table:
            table.clear()
            self._rendered_rows = []
        existing = len(self._rendered_rows)
        for channel, users, topic in page[existing:]:
            table.add_row(channel, users, topic, key=channel)
        self._rendered_rows = page
        self._update_status_and_more_button(len(matches))

    def _selected_channel(self) -> str | None:
        table = self.query_one("#channel-list-table", DataTable)
        if table.row_count == 0 or table.cursor_row is None:
            return None
        row = table.get_row_at(table.cursor_row)
        return str(row[0]) if row else None

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _trigger_server_refresh(self) -> None:
        self._loading = True
        self._visible_limit = self.PAGE_SIZE
        self._rendered_rows = []
        self.query_one("#channel-list-table", DataTable).clear()
        self.query_one("#load-more-channels", Button).disabled = True
        self.query_one("#channel-list-status", Static).update("Searching server…")
        refresh = getattr(self.app, "refresh_channel_browser", None)
        if callable(refresh):
            filter_value = self.query_one("#channel-list-filter", Input).value.strip()
            refresh(filter_value)

    @on(Input.Changed, "#channel-list-filter")
    def _on_filter_changed(self, event: Input.Changed) -> None:
        self._visible_limit = self.PAGE_SIZE
        self._render_rows(reset_table=True)

    @on(Input.Submitted, "#channel-list-filter")
    def _on_filter_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._trigger_server_refresh()

    @on(DataTable.RowSelected, "#channel-list-table")
    def _on_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.row_key and event.row_key.value is not None:
            self.dismiss(str(event.row_key.value))

    @on(Button.Pressed)
    def _on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "join-channel":
            selected = self._selected_channel()
            if selected:
                self.dismiss(selected)
            else:
                self.notify("Select a channel to join.")
        elif event.button.id == "load-more-channels":
            self._visible_limit += self.PAGE_SIZE
            self._render_rows(reset_table=False)
        elif event.button.id == "refresh-channel-list":
            self._trigger_server_refresh()
        elif event.button.id == "close-channel-list":
            self.dismiss(None)

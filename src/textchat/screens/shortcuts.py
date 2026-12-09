from textchat.commands.dispatcher import COMMAND_HELP
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button
from textual.widgets import DataTable
from textual.widgets import Label
from textual.widgets import Static


KEYBOARD_SHORTCUTS: tuple[tuple[str, str, str], ...] = (
    # Global & screens
    ("Ctrl+H", "Global", "Return to main IRC chat screen"),
    ("Ctrl+S", "Global", "Open Settings"),
    ("Ctrl+Q", "Global", "Open quit confirmation dialog"),
    ("Ctrl+Shift+C", "Global / Input", "Copy selected text to clipboard"),
    ("Esc", "Search / Modals", "Close search bar or dismiss dialog"),
    # Channel & PM tabs
    ("Ctrl+Tab / Ctrl+PgDn / Alt+Right", "Tabs", "Switch to next conversation tab"),
    (
        "Ctrl+Shift+Tab / Ctrl+PgUp / Alt+Left",
        "Tabs",
        "Switch to previous conversation tab",
    ),
    ("Alt+1 .. Alt+9", "Tabs", "Switch directly to tab 1–9"),
    ("Alt+U", "Tabs", "Jump to next unread tab (highlights/PMs first)"),
    ("Ctrl+Shift+Left", "Tabs", "Move active tab left"),
    ("Ctrl+Shift+Right", "Tabs", "Move active tab right"),
    ("Ctrl+W", "Tabs", "Close active channel or PM tab without parting"),
    # Search
    ("Ctrl+F", "IRC Chat", "Open in-channel message search bar"),
    ("Enter", "Search Bar", "Jump to next search match"),
    # Chat input & spell check
    ("Tab", "Chat Input", "Complete /command, #channel, or nickname"),
    ("Up / Down", "Chat Input", "Browse sent message & command history"),
    ("F2", "Chat Input", "Correct misspelled word and cycle suggestions"),
    ("F3", "Chat Input", "Add word at/before cursor to personal dictionary"),
    ("Cmd+V / Ctrl+Shift+V", "Chat Input", "Paste text as single-line IRC input"),
    ("Cmd+X", "Chat Input", "Cut selected input text"),
    # Modal helpers
    ("Enter", "Modals", "Submit topic, filter server list, or confirm path"),
)


def slash_command_rows() -> tuple[tuple[str, str, str], ...]:
    """Return ``(command, usage, description)`` rows derived from COMMAND_HELP."""
    rows: list[tuple[str, str, str]] = []
    for command, summary in COMMAND_HELP:
        usage, sep, description = summary.partition(" — ")
        if not sep:
            usage, description = command, summary
        rows.append((command, usage, description))
    return tuple(rows)


class ReferenceTableScreen(ModalScreen[None]):
    """Shared modal dialog displaying a read-only multi-column reference table."""

    BINDINGS = [Binding("escape", "close", "Close")]

    DIALOG_ID = "reference-dialog"
    TITLE_ID = "reference-title"
    TIP_ID = "reference-tip"
    TABLE_ID = "reference-table"
    ACTIONS_ID = "reference-actions"
    CLOSE_ID = "close-reference"

    TITLE_TEXT = ""
    TIP_TEXT = ""
    COLUMNS: tuple[str, ...] = ()

    def rows(self) -> tuple[tuple[str, ...], ...]:
        return ()

    def compose(self) -> ComposeResult:
        with Vertical(id=self.DIALOG_ID, classes="reference-dialog"):
            yield Label(
                self.TITLE_TEXT,
                id=self.TITLE_ID,
                classes="reference-title",
                markup=False,
            )
            yield Static(
                self.TIP_TEXT,
                id=self.TIP_ID,
                classes="reference-tip",
                markup=False,
            )
            yield DataTable(
                id=self.TABLE_ID,
                classes="reference-table",
                cursor_type="row",
            )
            with Horizontal(id=self.ACTIONS_ID, classes="reference-actions"):
                yield Button("Close", id=self.CLOSE_ID, variant="primary")

    def on_mount(self) -> None:
        table = self.query_one(f"#{self.TABLE_ID}", DataTable)
        table.add_columns(*self.COLUMNS)
        for row in self.rows():
            table.add_row(*row)
        table.focus()

    def action_close(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed)
    def _on_close_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == self.CLOSE_ID:
            self.dismiss(None)


class KeyboardShortcutsScreen(ReferenceTableScreen):
    """Read-only modal reference listing all application keyboard shortcuts."""

    DIALOG_ID = "shortcuts-dialog"
    TITLE_ID = "shortcuts-title"
    TIP_ID = "shortcuts-tip"
    TABLE_ID = "shortcuts-table"
    ACTIONS_ID = "shortcuts-actions"
    CLOSE_ID = "close-shortcuts"

    TITLE_TEXT = "Keyboard Shortcuts"
    TIP_TEXT = "Tip: Type /help in chat to view available IRC slash commands."
    COLUMNS = ("Shortcut", "Area", "Action")

    def rows(self) -> tuple[tuple[str, str, str], ...]:
        return KEYBOARD_SHORTCUTS


class SlashCommandsScreen(ReferenceTableScreen):
    """Read-only modal reference listing all supported IRC slash commands."""

    DIALOG_ID = "commands-dialog"
    TITLE_ID = "commands-title"
    TIP_ID = "commands-tip"
    TABLE_ID = "commands-table"
    ACTIONS_ID = "commands-actions"
    CLOSE_ID = "close-commands"

    TITLE_TEXT = "Slash Commands Guide"
    TIP_TEXT = (
        "Tip: Press Tab after / in chat to complete commands, or type /help <command>."
    )
    COLUMNS = ("Command", "Usage", "Description")

    def rows(self) -> tuple[tuple[str, str, str], ...]:
        return slash_command_rows()

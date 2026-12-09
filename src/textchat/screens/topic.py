from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button
from textual.widgets import Input
from textual.widgets import Label


class TopicScreen(ModalScreen[str | None]):
    """Modal editor for viewing, updating, or clearing a channel topic."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, channel: str, current_topic: str = "") -> None:
        super().__init__()
        self.channel = channel
        self.current_topic = current_topic

    def compose(self) -> ComposeResult:
        with Vertical(id="topic-dialog"):
            yield Label(
                f"Edit topic for ({self.channel})",
                id="topic-title",
                markup=False,
            )
            yield Input(
                value=self.current_topic,
                placeholder="Channel topic (empty clears topic)",
                id="topic-input",
            )
            with Horizontal(id="topic-actions"):
                yield Button("Save", id="save", variant="primary")
                yield Button("Clear", id="clear", variant="warning")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#topic-input", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.dismiss(event.value.strip())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            self.dismiss(self.query_one("#topic-input", Input).value.strip())
        elif event.button.id == "clear":
            self.dismiss("")
        else:
            self.dismiss(None)

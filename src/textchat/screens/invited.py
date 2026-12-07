from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button
from textual.widgets import Label


class InvitedScreen(ModalScreen[bool]):
    """Offer to join a channel after receiving an IRC INVITE."""

    BINDINGS = [Binding("escape", "decline", "Decline")]

    def __init__(self, channel: str, inviter: str) -> None:
        super().__init__()
        self.channel = channel
        self.inviter = inviter

    def compose(self) -> ComposeResult:
        with Vertical(id="invited-dialog"):
            yield Label(
                f"Invited to ({self.channel})",
                id="invited-title",
                markup=False,
            )
            yield Label(f"By {self.inviter}", markup=False)
            with Horizontal(id="invited-actions"):
                yield Button(f"Join {self.channel}", id="join", variant="primary")
                yield Button("Decline", id="decline")

    def action_decline(self) -> None:
        self.dismiss(False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "join")

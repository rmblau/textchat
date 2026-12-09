# Message widgets with lightweight IRC-specific interactions.
from textchat.screens.private_message import PrivateMessageScreen
from textual import events
from textual.widgets import Label


class ChatMessage(Label):
    """A chat line whose sender opens PMs and #channels open/join channel tabs."""

    def on_click(self, event: events.Click) -> None:
        metadata = event.style.meta or {}
        nickname = metadata.get("pm")
        if isinstance(nickname, str) and nickname:
            event.prevent_default()
            event.stop()
            self.app.push_screen(PrivateMessageScreen(nickname))
            return

        channel = metadata.get("channel")
        if isinstance(channel, str) and channel:
            event.prevent_default()
            event.stop()
            handler = getattr(self.app, "open_or_join_channel", None)
            if callable(handler):
                handler(channel)

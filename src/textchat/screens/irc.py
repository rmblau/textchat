from textchat.widgets.channeltree import ChannelTree
from textchat.widgets.input import ChatInput
from textchat.widgets.usertree import UserTree
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Button
from textual.widgets import Collapsible
from textual.widgets import Footer
from textual.widgets import Input
from textual.widgets import Static
from textual.widgets import TabbedContent


class IRCScreen(Screen):
    def compose(self) -> ComposeResult:
        with Horizontal(id="chat-layout"):
            yield ChannelTree("Channels", id="channel-sidebar")

            with Vertical(id="chat-column"):
                with Horizontal(id="search-bar"):
                    yield Input(placeholder="Search channel…", id="search-input")
                    yield Static("", id="search-status", markup=False)
                    yield Button("Prev", id="search-prev")
                    yield Button("Next", id="search-next")
                    yield Button("Close", id="search-close")
                with TabbedContent():
                    pass

            yield UserTree("Users", id="user-sidebar")
        with Horizontal(id="input-bar"):
            yield ChatInput(id="chat-input")
            yield Button("Reconnect", id="reconnect-button", variant="warning")
        yield Footer()

    async def on_mount(self) -> None:
        """Dock the optional topic bar beneath TabbedContent's tab strip."""
        self.query_one(ChannelTree).root.expand()
        self.query_one(UserTree).root.expand()
        tabbed = self.query_one(TabbedContent)
        await tabbed.mount(
            Collapsible(
                Horizontal(
                    Static("No channel selected", id="topic-bar", markup=False),
                    Button("Edit topic", id="edit-topic-button", disabled=True),
                    id="topic-row",
                ),
                title="Topic",
                collapsed=False,
                id="topic-container",
            )
        )
        refresh_topic = getattr(self.app, "_refresh_active_topic_bar", None)
        if callable(refresh_topic):
            refresh_topic()

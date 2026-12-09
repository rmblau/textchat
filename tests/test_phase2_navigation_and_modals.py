import asyncio
from types import SimpleNamespace

import textchat.ircchat as ircchat_module
from irc.client import NickMask
from textchat.client import IRCApp
from textchat.client import WhoisInfo
from textchat.ircchat import TextChat
from textchat.screens.channel_list import ChannelListScreen
from textchat.screens.irc import IRCScreen
from textchat.screens.whois import WhoisScreen
from textchat.utils.irc_formatting import MessageFormattingMixin
from textchat.widgets.chatmessage import ChatMessage
from textchat.widgets.input import ChatInput
from textual.widgets import Button
from textual.widgets import DataTable
from textual.widgets import Input
from textual.widgets import Static
from textual.widgets import TabbedContent


class FakeConnection:
    def __init__(self, nickname="alice"):
        self.nickname = nickname
        self.joined = []
        self.lists = []
        self.modes = []
        self.kicks = []

    def is_connected(self):
        return True

    def join(self, channel, key=""):
        self.joined.append((channel, key))

    def list(self, channels=None, server=""):
        self.lists.append((channels, server))

    def mode(self, target, command):
        self.modes.append((target, command))

    def kick(self, channel, nick, reason=""):
        self.kicks.append((channel, nick, reason))


def _prepare_app(monkeypatch, *, nickname="alice"):
    async def noop_async(*args, **kwargs):
        return None

    async def fake_spellcheck(self):
        return {"enabled": False, "delay_ms": 250, "suggestion_limit": 5}

    async def fake_logging(self):
        return {"enabled": False, "directory": "/tmp/textchat-test-logs"}

    async def fake_color(self):
        return "green"

    async def fake_servers(self):
        return [SimpleNamespace(id=1)]

    monkeypatch.setattr(ircchat_module, "create_table", noop_async)
    monkeypatch.setattr(
        TextChat, "request_macos_notification_permission", lambda self: None
    )
    monkeypatch.setattr(TextChat, "show_network_picker", noop_async)
    monkeypatch.setattr(
        ircchat_module.ChannelOperations, "get_spellcheck_settings", fake_spellcheck
    )
    monkeypatch.setattr(
        ircchat_module.ChannelOperations, "get_logging_settings", fake_logging
    )
    monkeypatch.setattr(
        ircchat_module.ChannelOperations, "get_sidebar_color", fake_color
    )
    monkeypatch.setattr(ircchat_module.ChannelOperations, "get_servers", fake_servers)

    app = TextChat()
    client = IRCApp(
        app=app,
        server_list=[("irc.example.test", 6667)],
        nickname=nickname,
        realname="Alice",
    )
    client.connection = FakeConnection(nickname=nickname)
    app.irc_client = client
    app.active_server_id = 1
    return app, client


def test_tab_keyboard_navigation_and_jump_to_unread(monkeypatch):
    app, _ = _prepare_app(monkeypatch)

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_server_status_tab()
            await app._ensure_channel_tab("#alpha")
            await app._ensure_channel_tab("#beta")
            await app._ensure_channel_tab("#gamma")
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)

            tabbed.active = "alpha"
            await pilot.pause()

            app.action_next_tab()
            await pilot.pause()
            assert tabbed.active == "beta"

            app.action_previous_tab()
            await pilot.pause()
            assert tabbed.active == "alpha"

            app.action_switch_tab(4)
            await pilot.pause()
            assert tabbed.active == "gamma"

            # Mark #alpha plain unread and #beta highlighted; jump_to_unread prefers #beta.
            app._set_tab_unread(tabbed.get_pane("alpha"), True, notification=False)
            app._set_tab_unread(tabbed.get_pane("beta"), True, notification=True)
            app.action_jump_to_unread()
            await pilot.pause()
            assert tabbed.active == "beta"

            app.action_jump_to_unread()
            await pilot.pause()
            assert tabbed.active == "alpha"

    asyncio.run(scenario())


def test_slash_command_and_channel_tab_completion(monkeypatch):
    app, client = _prepare_app(monkeypatch)

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#python")
            await app._ensure_channel_tab("#pypy")
            client.channels = ["#python", "#pypy"]
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "python"
            await pilot.pause()

            chat_input = app.get_screen("irc", IRCScreen).query_one(ChatInput)

            # Slash command completion.
            chat_input.value = "/whoi"
            chat_input.cursor_position = len(chat_input.value)
            assert app.complete_nickname(chat_input) is True
            assert chat_input.value == "/whois "

            # Channel name completion cycles matches.
            chat_input.value = "/join #py"
            chat_input.cursor_position = len(chat_input.value)
            assert app.complete_nickname(chat_input) is True
            assert chat_input.value == "/join #pypy"
            assert app.complete_nickname(chat_input) is True
            assert chat_input.value == "/join #python"

    asyncio.run(scenario())


def test_clickable_channel_links_and_exclude_url_fragments(monkeypatch):
    text = MessageFormattingMixin._message_text(
        "12:00 <bob> check #python and https://example.com/#frag"
    )
    chan_spans = [
        span
        for span in text.spans
        if span.style and getattr(span.style, "meta", {}).get("channel")
    ]
    assert len(chan_spans) == 1
    start, end, style = chan_spans[0]
    assert text.plain[start:end] == "#python"
    assert style.meta["channel"] == "#python"

    app, _ = _prepare_app(monkeypatch)
    opened = []
    monkeypatch.setattr(app, "open_or_join_channel", lambda ch: opened.append(ch))

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            msg = ChatMessage("test")
            app.get_screen("irc", IRCScreen).query_one(TabbedContent).mount(msg)
            await pilot.pause()
            fake_event = SimpleNamespace(
                style=SimpleNamespace(meta={"channel": "#python"}),
                prevent_default=lambda: None,
                stop=lambda: None,
            )
            msg.on_click(fake_event)
            assert opened == ["#python"]

    asyncio.run(scenario())


def test_whois_moderation_and_channel_browser_modals(monkeypatch):
    app, client = _prepare_app(monkeypatch)
    monkeypatch.setattr(
        "textchat.client.ChannelOperations.add_channel_to_list",
        lambda *args, **kwargs: asyncio.sleep(0),
    )

    async def scenario():
        async with app.run_test(size=(100, 35)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            app.add_to_tree("#alpha", {"@alice", "bob"})
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            # Operator opens WhoisScreen and clicks Ban.
            app.handle_whois_result(
                WhoisInfo(nickname="bob", username="b", hostname="h")
            )
            await pilot.pause()
            assert isinstance(app.screen, WhoisScreen)
            await pilot.click("#mod-ban")
            await pilot.pause()
            assert ("#alpha", "+b bob!*@*") in client.connection.modes

            # Channel browser modal filters and joins selected channel.
            client._channel_list_entries = [
                ("#python", "42", "Python chat"),
                ("#rust", "15", "Rust chat"),
            ]
            await app._handle_chat_command("/channels")
            await pilot.pause()
            assert isinstance(app.screen, ChannelListScreen)

            filter_input = app.screen.query_one("#channel-list-filter", Input)
            filter_input.value = "rust"
            await pilot.pause()
            table = app.screen.query_one("#channel-list-table", DataTable)
            assert table.row_count == 1
            assert str(table.get_row_at(0)[0]) == "#rust"

            await pilot.click("#join-channel")
            await pilot.pause()
            assert ("#rust", "") in client.connection.joined

    asyncio.run(scenario())


def test_channel_browser_lazy_loads_pages_suppresses_status_flood_and_uses_elist_u(
    monkeypatch,
):
    app, client = _prepare_app(monkeypatch)

    async def scenario():
        async with app.run_test(size=(100, 35)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_server_status_tab()

            # Advertise RPL_ISUPPORT ELIST=MNUCT (user-count LIST >N supported).
            client.on_featurelist(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=[
                        "ELIST=MNUCT",
                        "SAFELIST",
                        "are supported by this server",
                    ],
                    tags=[],
                ),
            )
            assert client.isupport.get("ELIST") == "MNUCT"

            await app._handle_chat_command("/channels")
            await pilot.pause()
            assert isinstance(app.screen, ChannelListScreen)
            assert client.connection.lists == [([">5"], "")]

            # Simulate 150 channels arriving in a burst; Status tab stays untouched.
            client.on_liststart(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["Channel", "Users Name"],
                    tags=[],
                ),
            )
            for idx in range(150):
                client.on_list(
                    None,
                    SimpleNamespace(
                        source=NickMask("irc.example.test"),
                        arguments=[f"#chan-{idx:03d}", str(idx + 6), f"Topic {idx}"],
                        tags=[],
                    ),
                )
            client.on_listend(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["End of /LIST"],
                    tags=[],
                ),
            )
            await pilot.pause()

            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            status_msgs = list(
                tabbed.get_pane(app.SERVER_STATUS_TAB_ID).query(ChatMessage)
            )
            assert status_msgs == []

            table = app.screen.query_one("#channel-list-table", DataTable)
            load_more = app.screen.query_one("#load-more-channels", Button)
            status_label = str(
                app.screen.query_one("#channel-list-status", Static).render()
            )
            assert table.row_count == 100
            assert load_more.disabled is False
            assert "Showing 100 of 150 channels" in status_label

            # Clicking Load more appends the remaining 50 rows lazily.
            await pilot.click("#load-more-channels")
            await pilot.pause()
            assert table.row_count == 150
            assert load_more.disabled is True

            # Submitting a keyword in the filter queries the server with *python*.
            filter_input = app.screen.query_one("#channel-list-filter", Input)
            filter_input.value = "python"
            filter_input.focus()
            await pilot.press("enter")
            await pilot.pause()
            assert client.connection.lists[-1] == (["*python*"], "")

    asyncio.run(scenario())

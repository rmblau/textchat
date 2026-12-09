import asyncio
from types import SimpleNamespace

import textchat.client as client_module
import textchat.ircchat as ircchat_module
from irc.client import NickMask
from textchat.client import IRCApp
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.widgets.chatmessage import ChatMessage
from textchat.widgets.input import ChatInput
from textual.widgets import TabbedContent


class FakeConnection:
    def __init__(self, nickname="alice"):
        self.nickname = nickname
        self.joined = []
        self.topics = []
        self.notices = []
        self.privmsgs = []
        self.items = []
        self.lists = []
        self.quits = []
        self.connected = True

    def is_connected(self):
        return self.connected

    def join(self, channel, key=""):
        self.joined.append((channel, key))

    def topic(self, channel, new_topic=None):
        self.topics.append((channel, new_topic))

    def notice(self, target, text):
        self.notices.append((target, text))

    def privmsg(self, target, text):
        self.privmsgs.append((target, text))

    def send_items(self, *items):
        self.items.append(items)

    def list(self, channels=None, server=""):
        self.lists.append((channels, server))

    def quit(self, message=""):
        self.quits.append(message)


def _prepare_test_app(monkeypatch, *, nickname="alice", connection=None):
    async def noop_async(*args, **kwargs):
        return None

    async def fake_spellcheck_settings(self):
        return {"enabled": False, "delay_ms": 250, "suggestion_limit": 5}

    async def fake_logging_settings(self):
        return {"enabled": False, "directory": "/tmp/textchat-test-logs"}

    async def fake_sidebar_color(self):
        return "green"

    async def fake_servers(self):
        return [SimpleNamespace(id=1)]

    monkeypatch.setattr(ircchat_module, "create_table", noop_async)
    monkeypatch.setattr(
        TextChat, "request_macos_notification_permission", lambda self: None
    )
    monkeypatch.setattr(TextChat, "show_network_picker", noop_async)
    monkeypatch.setattr(
        ircchat_module.ChannelOperations,
        "get_spellcheck_settings",
        fake_spellcheck_settings,
    )
    monkeypatch.setattr(
        ircchat_module.ChannelOperations,
        "get_logging_settings",
        fake_logging_settings,
    )
    monkeypatch.setattr(
        ircchat_module.ChannelOperations,
        "get_sidebar_color",
        fake_sidebar_color,
    )
    monkeypatch.setattr(
        ircchat_module.ChannelOperations,
        "get_servers",
        fake_servers,
    )

    app = TextChat()
    client = IRCApp(
        app=app,
        server_list=[("irc.example.test", 6667)],
        nickname=nickname,
        realname="Alice",
    )
    client.connection = connection or FakeConnection(nickname=nickname)
    app.irc_client = client
    app.active_server_id = 1
    return app, client


def test_intercept_join_validates_missing_args_and_supports_channel_keys(monkeypatch):
    added_channels = []

    async def fake_add_channel(self, channel, server_id):
        added_channels.append((channel, server_id))

    async def fake_ensure_tab(channel):
        return None

    monkeypatch.setattr(
        client_module.ChannelOperations,
        "add_channel_to_list",
        fake_add_channel,
    )

    notifications = []
    app = SimpleNamespace(
        active_server_id=7,
        notify=lambda msg, **kw: notifications.append(msg),
        _ensure_channel_tab=fake_ensure_tab,
    )
    client = IRCApp(
        app=app,
        server_list=[("irc.example.test", 6667)],
        nickname="alice",
        realname="Alice",
    )
    client.connection = FakeConnection()

    async def scenario():
        assert await client._intercept_join("/join") is True
        assert await client._intercept_join("/join   ") is True
        assert notifications == [
            "Usage: /join <channel> [key]",
            "Usage: /join <channel> [key]",
        ]
        assert await client._intercept_join("/joinfoo #bar") is False

        assert await client._intercept_join("/join #secret hunter2") is True
        assert client.connection.joined == [("#secret", "hunter2")]
        assert added_channels == [("#secret", 7)]

        assert await client._intercept_join("/join #open") is True
        assert client.connection.joined[-1] == ("#open", "")

    asyncio.run(scenario())


def test_topic_notice_away_back_and_list_commands_and_replies(monkeypatch):
    app, client = _prepare_test_app(monkeypatch)
    notifications = []
    monkeypatch.setattr(app, "notify", lambda msg, **kw: notifications.append(msg))

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_server_status_tab()
            await app._ensure_channel_tab("#alpha")
            await app._ensure_channel_tab("#beta")
            app.add_to_tree("#alpha", {"@alice"})
            app.add_to_tree("#beta", {"!alice"})
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            await app._handle_chat_command("/topic")
            await app._handle_chat_command("/topic New channel topic")
            await app._handle_chat_command("/topic #beta Beta topic")
            assert client.connection.topics == [
                ("#alpha", None),
                ("#alpha", "New channel topic"),
                ("#beta", "Beta topic"),
            ]

            await app._handle_chat_command("/notice")
            await app._handle_chat_command("/notice #alpha Heads up")
            await app._handle_chat_command("/notice @bob Ping")
            assert "Usage: /notice <target> <message>" in notifications
            assert client.connection.notices == [
                ("#alpha", "Heads up"),
                ("bob", "Ping"),
            ]

            await app._handle_chat_command("/away Lunch break")
            await app._handle_chat_command("/back")
            assert client.connection.items == [
                ("AWAY", ":Lunch break"),
                ("AWAY",),
            ]

            client.on_nowaway(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["You have been marked as being away"],
                    tags=[],
                ),
            )
            client.on_unaway(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["You are no longer marked as being away"],
                    tags=[],
                ),
            )

            await app._handle_chat_command("/list #py*")
            await app._handle_chat_command("/list")
            assert client.connection.lists == [
                (["#py*"], ""),
                (None, ""),
            ]
            client.on_liststart(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["Channel", "Users Name"],
                    tags=[],
                ),
            )
            client.on_list(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["#python", "42", "Python discussion"],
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

            alpha_lines = [
                str(m.render()) for m in tabbed.get_pane("alpha").query(ChatMessage)
            ]
            assert any("(notice) Heads up" in line for line in alpha_lines)

            status_lines = "\n".join(
                str(m.render())
                for m in tabbed.get_pane(app.SERVER_STATUS_TAB_ID).query(ChatMessage)
            )
            assert "marked as being away" in status_lines
            assert "no longer marked as being away" in status_lines
            assert "#python (42 users): Python discussion" in status_lines
            assert "End of /LIST" in status_lines

    asyncio.run(scenario())


def test_clear_help_unknown_command_disconnect_and_reconnect(monkeypatch):
    app, client = _prepare_test_app(monkeypatch)
    notifications = []
    reconnect_calls = []
    monkeypatch.setattr(app, "notify", lambda msg, **kw: notifications.append(msg))
    monkeypatch.setattr(
        app,
        "reconnect_current_server",
        lambda: asyncio.sleep(0, result=reconnect_calls.append(True)),
    )
    stopped = []
    monkeypatch.setattr(client, "stop", lambda: stopped.append(True))

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            # Unknown slash command warns locally instead of sending PRIVMSG.
            chat_input = app.get_screen("irc", IRCScreen).query_one(
                "#chat-input", ChatInput
            )
            chat_input.value = "/doesnotexist arg"
            await chat_input.action_submit()
            await pilot.pause()
            assert client.connection.privmsgs == []
            assert any("Unknown command: /doesnotexist" in msg for msg in notifications)

            # /help renders command usage; /clear clears messages from active tab.
            await app._handle_chat_command("/help")
            await pilot.pause()
            alpha_pane = tabbed.get_pane("alpha")
            help_lines = "\n".join(
                str(m.render()) for m in alpha_pane.query(ChatMessage)
            )
            assert "/topic" in help_lines
            assert "/disconnect" in help_lines

            await app._handle_chat_command("/clear")
            await pilot.pause()
            assert list(alpha_pane.query(ChatMessage)) == []

            # /disconnect keeps tabs open, marks UI disconnected, and /reconnect still works.
            conn = client.connection
            await app._handle_chat_command("/disconnect Stepping out")
            await pilot.pause()
            assert conn.quits == ["Stepping out"]
            assert stopped == [True]
            assert app.irc_client is None
            assert app.connection_lost is True
            assert tabbed.get_tab("alpha").label_text == "(#alpha)"

            chat_input.value = "/reconnect"
            await chat_input.action_submit()
            await pilot.pause()
            assert reconnect_calls == [True]

    asyncio.run(scenario())

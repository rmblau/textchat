import asyncio
from types import SimpleNamespace

import textchat.ircchat as ircchat_module
from irc.client import InvalidCharacters
from irc.client import MessageTooLong
from textchat.client import IRCApp
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.utils.irc_message import mentions_nickname
from textchat.utils.irc_message import split_irc_message
from textchat.widgets.chatmessage import ChatMessage
from textual.widgets import TabbedContent


class FakeConnection:
    def __init__(self, *, error=None):
        self.messages = []
        self.actions = []
        self.error = error

    def privmsg(self, target, message):
        if self.error is not None:
            raise self.error
        self.messages.append((target, message))

    def action(self, target, action):
        if self.error is not None:
            raise self.error
        self.actions.append((target, action))


def _prepare_test_app(monkeypatch, *, nickname="al", connection=None):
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
    app.irc_client = SimpleNamespace(
        nickname=nickname,
        connection=connection or FakeConnection(),
    )
    return app


def test_split_irc_message_respects_512_byte_limit_utf8_and_word_boundaries():
    target = "#python"
    long_text = " ".join(["hello"] * 120)
    chunks = split_irc_message(target, long_text)

    assert len(chunks) >= 2
    assert " ".join(chunks) == long_text
    for chunk in chunks:
        wire = f"PRIVMSG {target} :{chunk}\r\n".encode("utf-8")
        assert len(wire) <= 512

    emoji_text = "😀" * 160
    emoji_chunks = split_irc_message(target, emoji_text)
    assert len(emoji_chunks) >= 2
    assert "".join(emoji_chunks) == emoji_text
    for chunk in emoji_chunks:
        wire = f"PRIVMSG {target} :{chunk}\r\n".encode("utf-8")
        assert len(wire) <= 512

    action_chunks = split_irc_message(target, long_text, is_action=True)
    for chunk in action_chunks:
        wire = f"PRIVMSG {target} :\x01ACTION {chunk}\x01\r\n".encode("utf-8")
        assert len(wire) <= 512

    try:
        split_irc_message("#" + "x" * 510, "hi")
    except MessageTooLong:
        pass
    else:
        raise AssertionError("Expected MessageTooLong for oversized target")


def test_send_plain_message_and_action_split_long_text_and_handle_errors(monkeypatch):
    conn = FakeConnection()
    app = _prepare_test_app(monkeypatch, nickname="tester", connection=conn)
    warnings = []
    monkeypatch.setattr(
        app, "notify", lambda msg, **kw: warnings.append((msg, kw.get("severity")))
    )

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#chat")
            app.get_screen("irc", IRCScreen).query_one(TabbedContent).active = "chat"
            await pilot.pause()

            long_message = " ".join(["word"] * 130)
            await app._send_plain_message(long_message)
            assert len(conn.messages) >= 2
            assert all(t == "#chat" for t, _ in conn.messages)
            assert " ".join(part for _, part in conn.messages) == long_message

            long_action = " ".join(["waves"] * 130)
            await app._send_action(long_action)
            assert len(conn.actions) >= 2
            assert all(t == "#chat" for t, _ in conn.actions)
            assert " ".join(part for _, part in conn.actions) == long_action

            pane = app.get_screen("irc", IRCScreen).query_one(TabbedContent).active_pane
            before_count = len(list(pane.query(ChatMessage)))

            conn.error = MessageTooLong("too long")
            await app._send_plain_message("short")
            conn.error = InvalidCharacters("bad chars")
            await app._send_action("jumps")

            assert len(list(pane.query(ChatMessage))) == before_count
            assert len(warnings) == 2
            assert all(sev == "warning" for _, sev in warnings)

    asyncio.run(scenario())


def test_intercept_msg_splits_long_private_messages_and_handles_message_too_long():
    notifications = []
    sent_ui = []

    async def display_pm(nickname, msg):
        sent_ui.append((nickname, msg))

    app = SimpleNamespace(
        notify=lambda msg, **kw: notifications.append(msg),
        display_sent_private_message=display_pm,
    )
    client = IRCApp(
        app=app,
        server_list=[("irc.example.test", 6667)],
        nickname="tester",
        realname="Test User",
    )
    client.connection = FakeConnection()

    long_pm = " ".join(["secret"] * 120)
    asyncio.run(client._intercept_msg(f"/msg bob {long_pm}"))

    assert len(client.connection.messages) >= 2
    assert " ".join(part for _, part in client.connection.messages) == long_pm
    assert sent_ui == client.connection.messages
    assert notifications == []

    client.connection = FakeConnection(error=MessageTooLong("too long"))
    asyncio.run(client._intercept_msg("/msg bob hello"))
    assert len(notifications) == 1
    assert "512-byte limit" in notifications[0]


def test_mentions_nickname_word_boundaries_and_irc_highlights(monkeypatch):
    assert mentions_nickname("Matt", "hey matt!") is True
    assert mentions_nickname("Matt", "@MATT, look") is True
    assert mentions_nickname("[matt]", "ping [MATT]:") is True
    assert (
        mentions_nickname("al", "already in general with alice and al2 or foo_al")
        is False
    )
    assert mentions_nickname("al", "hey Al, ready?") is True

    app = _prepare_test_app(monkeypatch, nickname="al")
    desktop_notices = []
    monkeypatch.setattr(
        app,
        "_notify",
        lambda msg, title="Textchat": desktop_notices.append((title, msg)),
    )

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#general")
            app.get_screen("irc", IRCScreen).query_one(TabbedContent).active = "general"
            await pilot.pause()

            app.irc_message("12:00", "#general", "bob", "already ready alice", None)
            app.irc_action(
                "12:01", "#general", "bob", "mentions general", allow_highlight=True
            )
            assert desktop_notices == []

            app.irc_message("12:02", "#general", "bob", "Hey AL!", None)
            app.irc_action(
                "12:03", "#general", "bob", "waves at Al:", allow_highlight=True
            )
            await pilot.pause()

            assert len(desktop_notices) == 2
            pane = (
                app.get_screen("irc", IRCScreen)
                .query_one(TabbedContent)
                .get_pane("general")
            )
            messages = list(pane.query(ChatMessage))
            assert [m.has_class("highlight") for m in messages] == [
                False,
                False,
                True,
                True,
            ]

    asyncio.run(scenario())


def test_user_modes_via_mode_umode_umodeis_and_ui_display(monkeypatch):
    recorded_modes = []
    fake_app = SimpleNamespace(
        notify=lambda *a, **kw: None,
        handle_user_mode=lambda *a, **kw: recorded_modes.append((a, kw)),
    )
    client = IRCApp(
        app=fake_app,
        server_list=[("irc.example.test", 6667)],
        nickname="alice",
        realname="Alice",
    )

    client.on_mode(
        None,
        SimpleNamespace(
            target="alice",
            source=SimpleNamespace(nick="alice"),
            arguments=["+iw"],
            tags=[],
        ),
    )
    assert client.user_modes == {"i", "w"}
    assert recorded_modes[-1][0][:4] == ("alice", "+iw", "alice", "iw")
    assert recorded_modes[-1][1] == {"is_snapshot": False}

    client.on_umode(
        None,
        SimpleNamespace(
            target="alice",
            source=SimpleNamespace(nick="OperServ"),
            arguments=["-w+x"],
            tags=[],
        ),
    )
    assert client.user_modes == {"i", "x"}
    assert recorded_modes[-1][0][:4] == ("alice", "-w+x", "OperServ", "ix")

    client.on_umodeis(
        None,
        SimpleNamespace(
            target="alice",
            source=None,
            arguments=["+Rz"],
            tags=[],
        ),
    )
    assert client.user_modes == {"R", "z"}
    assert recorded_modes[-1][0][:4] == ("alice", "+Rz", "Server", "Rz")
    assert recorded_modes[-1][1] == {"is_snapshot": True}

    app = _prepare_test_app(monkeypatch, nickname="alice")

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#chat")
            app.get_screen("irc", IRCScreen).query_one(TabbedContent).active = "chat"
            await pilot.pause()

            app.handle_user_mode("alice", "+i", "alice", "i", "12:05")
            await pilot.pause()

            pane = app.get_screen("irc", IRCScreen).query_one(TabbedContent).active_pane
            rendered = [str(m.render()) for m in pane.query(ChatMessage)]
            assert any("sets user mode +i on alice" in line for line in rendered)

    asyncio.run(scenario())

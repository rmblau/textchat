import asyncio
from types import SimpleNamespace

import textchat.ircchat as ircchat_module
from irc.client import NickMask
from textchat.client import IRCApp
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.widgets.chatmessage import ChatMessage
from textual.widgets import TabbedContent


class FakeConnection:
    def __init__(self, nickname="alice"):
        self.nickname = nickname
        self.messages = []
        self.joined = []
        self.nick_changes = []

    def get_nickname(self):
        return self.nickname

    def join(self, channel):
        self.joined.append(channel)

    def privmsg(self, target, message):
        self.messages.append((target, message))

    def nick(self, new_nick):
        self.nick_changes.append(new_nick)
        self.nickname = new_nick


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
    app.irc_client = SimpleNamespace(
        nickname=nickname,
        connection=connection or FakeConnection(nickname=nickname),
    )
    return app


def test_server_status_tab_lifecycle_and_send_guard(monkeypatch):
    conn = FakeConnection(nickname="alice")
    app = _prepare_test_app(monkeypatch, nickname="alice", connection=conn)
    notices = []
    monkeypatch.setattr(app, "notify", lambda msg, **kw: notices.append(msg))

    fake_server = SimpleNamespace(
        id=1,
        profile_name="Libera",
        connection_address="irc.libera.chat",
        server_address="irc.libera.chat",
        port=6697,
        nickname="alice",
        password="",
        znc_username=None,
        znc_network=None,
        use_tls=True,
        sasl_login=False,
    )

    async def fake_get_server_info(self, server_id=None):
        return fake_server

    async def fake_set_active_server(self, server_id):
        return None

    async def fake_load_channels(server_id):
        return ["#alpha"]

    monkeypatch.setattr(
        ircchat_module.ChannelOperations,
        "get_server_info",
        fake_get_server_info,
    )
    monkeypatch.setattr(
        ircchat_module.ChannelOperations,
        "set_active_server",
        fake_set_active_server,
    )
    monkeypatch.setattr(ircchat_module, "load_channels", fake_load_channels)
    monkeypatch.setattr(
        app,
        "_make_irc_client",
        lambda server, channels: SimpleNamespace(
            nickname="alice",
            connection=conn,
            start_event_loop=lambda: None,
            stop=lambda: None,
        ),
    )

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()

            await app.connect_saved_server(1)
            await pilot.pause()

            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            status_pane = tabbed.get_pane(app.SERVER_STATUS_TAB_ID)
            assert status_pane.name == "Status"
            assert tabbed.get_pane("alpha").name == "#alpha"

            # Server status tab cannot be closed via Ctrl+W / /close.
            tabbed.active = app.SERVER_STATUS_TAB_ID
            await pilot.pause()
            await app.action_close_current_tab()
            await pilot.pause()
            assert tabbed.get_pane(app.SERVER_STATUS_TAB_ID) is status_pane

            # Typing plain text while on the Status tab does not PRIVMSG "Status".
            await app._send_plain_message("hello server")
            assert conn.messages == []
            assert any("switch to a channel" in msg.lower() for msg in notices)

    asyncio.run(scenario())


def test_motd_server_notices_and_channel_notices(monkeypatch):
    app = _prepare_test_app(monkeypatch, nickname="alice")
    app.irc_client = IRCApp(
        app=app,
        server_list=[("irc.example.test", 6667)],
        nickname="alice",
        realname="Alice",
    )
    app.irc_client.connection = FakeConnection(nickname="alice")
    client = app.irc_client

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_server_status_tab()
            await app._ensure_channel_tab("#python")
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "python"
            await pilot.pause()

            client.on_welcome(
                client.connection,
                SimpleNamespace(
                    target="alice",
                    source=NickMask("irc.example.test"),
                    arguments=["Welcome to ExampleNet"],
                    tags=[],
                ),
            )
            client.on_motdstart(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["- ExampleNet Message of the Day -"],
                    tags=[],
                ),
            )
            client.on_motd(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["- Be excellent to each other."],
                    tags=[],
                ),
            )
            client.on_endofmotd(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["End of /MOTD command."],
                    tags=[],
                ),
            )
            client.on_nomotd(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["MOTD File is missing"],
                    tags=[],
                ),
            )
            # Server notice (hostname source / "*" target) goes to Status tab.
            client.on_privnotice(
                None,
                SimpleNamespace(
                    target="*",
                    source=NickMask("irc.example.test"),
                    arguments=["*** Checking Ident"],
                    tags=[],
                ),
            )
            # User/service notice (NickServ) still opens/routes to PM tab.
            client.on_privnotice(
                None,
                SimpleNamespace(
                    target="alice",
                    source=NickMask("NickServ!NickServ@services."),
                    arguments=["This nickname is registered."],
                    tags=[],
                ),
            )
            # Channel notice via pubnotice and direct on_notice.
            client.on_pubnotice(
                None,
                SimpleNamespace(
                    target="#python",
                    source=NickMask("ChanServ!ChanServ@services."),
                    arguments=["Topic locked."],
                    tags=[],
                ),
            )
            client.on_notice(
                None,
                SimpleNamespace(
                    target="#python",
                    source=NickMask("Oper!oper@staff"),
                    arguments=["Maintenance soon."],
                    tags=[],
                ),
            )
            await pilot.pause()

            status_lines = [
                str(m.render())
                for m in tabbed.get_pane(app.SERVER_STATUS_TAB_ID).query(ChatMessage)
            ]
            joined_status = "\n".join(status_lines)
            assert "Welcome to ExampleNet" in joined_status
            assert "Message of the Day" in joined_status
            assert "Be excellent to each other." in joined_status
            assert "End of /MOTD command." in joined_status
            assert "MOTD File is missing" in joined_status
            assert "*** Checking Ident" in joined_status
            assert "This nickname is registered." not in joined_status
            assert tabbed.get_tab(app.SERVER_STATUS_TAB_ID).label_text == "Status (1)"

            pm_lines = [
                str(m.render()) for m in tabbed.get_pane("nickserv").query(ChatMessage)
            ]
            assert any("This nickname is registered." in line for line in pm_lines)

            python_lines = [
                str(m.render()) for m in tabbed.get_pane("python").query(ChatMessage)
            ]
            assert any("(notice) Topic locked." in line for line in python_lines)
            assert any("(notice) Maintenance soon." in line for line in python_lines)

    asyncio.run(scenario())


def test_numeric_irc_errors_and_nicknameinuse_recovery(monkeypatch):
    status_calls = []
    notifications = []
    app = SimpleNamespace(
        notify=lambda msg, **kw: notifications.append((msg, kw.get("severity"))),
        handle_server_status=lambda *a, **kw: status_calls.append((a, kw)),
    )
    conn = FakeConnection(nickname="alice")
    client = IRCApp(
        app=app,
        server_list=[("irc.example.test", 6667)],
        nickname="alice",
        realname="Alice",
    )
    client.connection = conn

    # Pre-welcome 433 retries with trailing underscore.
    client.on_nicknameinuse(
        conn,
        SimpleNamespace(
            source=NickMask("irc.example.test"),
            arguments=["alice", "Nickname is already in use"],
            tags=[],
        ),
    )
    assert conn.nick_changes == ["alice_"]
    assert status_calls[-1][0][2] == "alice: Nickname is already in use"
    assert status_calls[-1][1]["notify_severity"] == "warning"

    # Once welcomed, 433 logs error without altering nick automatically.
    client._welcomed = True
    client.on_nicknameinuse(
        conn,
        SimpleNamespace(
            source=NickMask("irc.example.test"),
            arguments=["bob", "Nickname is already in use"],
            tags=[],
        ),
    )
    assert conn.nick_changes == ["alice_"]
    assert status_calls[-1][0][2] == "bob: Nickname is already in use"

    # Channel & permission error numerics + ERROR line.
    for handler_name, args, expected in (
        (
            "on_bannedfromchan",
            ["#secret", "Cannot join channel (+b)"],
            "#secret: Cannot join channel (+b)",
        ),
        (
            "on_inviteonlychan",
            ["#vip", "Cannot join channel (+i)"],
            "#vip: Cannot join channel (+i)",
        ),
        (
            "on_notonchannel",
            ["#python", "You're not on that channel"],
            "#python: You're not on that channel",
        ),
        (
            "on_chanoprivsneeded",
            ["#python", "You're not channel operator"],
            "#python: You're not channel operator",
        ),
        (
            "on_badchannelkey",
            ["#locked", "Cannot join channel (+k)"],
            "#locked: Cannot join channel (+k)",
        ),
        ("on_unknowncommand", ["FOOBAR", "Unknown command"], "FOOBAR: Unknown command"),
    ):
        getattr(client, handler_name)(
            conn,
            SimpleNamespace(
                source=NickMask("irc.example.test"), arguments=args, tags=[]
            ),
        )
        assert status_calls[-1][0][2] == expected
        assert status_calls[-1][1]["mark_unread"] is True
        assert status_calls[-1][1]["notify_severity"] == "warning"

    client.on_error(
        conn,
        SimpleNamespace(
            source=NickMask("irc.example.test"),
            arguments=["Closing Link: ping timeout"],
            tags=[],
        ),
    )
    assert status_calls[-1][0][2] == "Closing Link: ping timeout"
    assert status_calls[-1][1]["notify_severity"] == "error"

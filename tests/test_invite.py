import asyncio
from types import SimpleNamespace

import textchat.client as client_module
import textchat.ircchat as ircchat_module
from textchat.client import IRCApp
from textchat.ircchat import TextChat
from textchat.screens.invited import InvitedScreen
from textchat.screens.irc import IRCScreen
from textchat.widgets.chatmessage import ChatMessage
from textual.widgets import TabbedContent


class FakeConnection:
    def __init__(self):
        self.invites = []
        self.joins = []

    def invite(self, nickname, channel):
        self.invites.append((nickname, channel))

    def join(self, channel):
        self.joins.append(channel)


def _prepare_test_app(monkeypatch, tmp_path):
    async def noop_async(*args, **kwargs):
        return None

    async def fake_spellcheck_settings(self):
        return {"enabled": False, "delay_ms": 250, "suggestion_limit": 5}

    async def fake_logging_settings(self):
        return {"enabled": False, "directory": str(tmp_path)}

    async def fake_sidebar_color(self):
        return "green"

    async def fake_servers(self):
        return [SimpleNamespace(id=1)]

    monkeypatch.setattr(ircchat_module, "create_table", noop_async)
    monkeypatch.setattr(
        TextChat, "request_macos_notification_permission", lambda self: None
    )
    monkeypatch.setattr(
        TextChat, "send_macos_notification", lambda self, title, message: None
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
    monkeypatch.setattr(
        client_module.ChannelOperations,
        "add_channel_to_list",
        noop_async,
    )

    app = TextChat()
    client = IRCApp(
        app=app,
        server_list=[("irc.example.test", 6667)],
        nickname="tester",
        realname="Test User",
        channels=["#alpha"],
    )
    client.connection = FakeConnection()
    app.irc_client = client
    return app, client


def test_intercept_invite_sends_command_and_validates_arguments():
    app = SimpleNamespace(notifications=[])
    app.notify = app.notifications.append
    client = IRCApp(
        app=app,
        server_list=[("irc.example.test", 6667)],
        nickname="tester",
        realname="Test User",
    )
    client.connection = FakeConnection()

    assert asyncio.run(client._intercept_invite("/invite @alice #python")) is True
    assert client.connection.invites == [("alice", "#python")]
    assert app.notifications == []

    assert asyncio.run(client._intercept_invite("/invite alice")) is True
    assert app.notifications[-1] == "Usage: /invite <nickname> <channel>"

    assert asyncio.run(client._intercept_invite("/invite alice python")) is True
    assert app.notifications[-1] == "Usage: /invite <nickname> <channel>"


def test_invite_command_in_chat_uses_active_channel_and_logs_confirmation(
    monkeypatch, tmp_path
):
    async def scenario():
        app, client = _prepare_test_app(monkeypatch, tmp_path)
        async with app.run_test(size=(80, 20)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            assert "/invite" in app.action_list
            await app._handle_chat_command("/invite +bob")
            await pilot.pause()
            assert client.connection.invites == [("bob", "#alpha")]

            # Explicit channel argument overrides the active tab.
            await app._handle_chat_command("/invite carol #beta")
            await pilot.pause()
            assert client.connection.invites == [
                ("bob", "#alpha"),
                ("carol", "#beta"),
            ]

            # Server RPL_INVITING renders confirmation into #alpha.
            client.on_inviting(
                client.connection,
                SimpleNamespace(arguments=["bob", "#alpha"]),
            )
            await pilot.pause()
            messages = [
                str(widget.content)
                for widget in tabbed.get_pane("alpha").query(ChatMessage)
            ]
            assert any("Invited bob to #alpha" in line for line in messages)

    asyncio.run(scenario())


def test_incoming_invite_opens_dialog_and_joins_when_accepted(monkeypatch, tmp_path):
    async def scenario():
        app, client = _prepare_test_app(monkeypatch, tmp_path)
        async with app.run_test(size=(80, 20)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()

            client.on_invite(
                client.connection,
                SimpleNamespace(
                    source=SimpleNamespace(nick="alice"),
                    arguments=["#secret"],
                ),
            )
            await pilot.pause()
            assert isinstance(app.screen, InvitedScreen)

            await pilot.click("#join")
            await pilot.pause()
            assert not isinstance(app.screen, InvitedScreen)
            assert client.connection.joins == ["#secret"]
            assert "#secret" in client.channels

    asyncio.run(scenario())

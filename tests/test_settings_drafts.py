import asyncio
from types import SimpleNamespace

import textchat.ircchat as ircchat_module
import textchat.screens.settings as settings_module
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.screens.settings import SettingsScreen
from textchat.widgets.input import ChatInput
from textual.widgets import Input
from textual.widgets import TabbedContent


def test_settings_inputs_do_not_overwrite_chat_draft_or_send_messages(
    monkeypatch, tmp_path
):
    sent_messages = []
    server = SimpleNamespace(
        id=1,
        profile_name="ZNC",
        connection_address="znc.example.test",
        server_address="znc.example.test",
        port=6697,
        nickname="admin",
        password="secret",
        znc_username="admin",
        znc_network="",
        use_tls=True,
        sasl_login=False,
    )

    async def noop_async(*args, **kwargs):
        return None

    async def fake_spellcheck_settings(self):
        return {"enabled": False, "delay_ms": 250, "suggestion_limit": 5}

    async def fake_logging_settings(self):
        return {"enabled": False, "directory": str(tmp_path)}

    async def fake_sidebar_color(self):
        return "green"

    async def fake_servers(self):
        return [server]

    async def fake_server_info(self, server_id=None):
        return server

    monkeypatch.setattr(ircchat_module, "create_table", noop_async)
    monkeypatch.setattr(settings_module, "create_table", noop_async)
    monkeypatch.setattr(
        TextChat, "request_macos_notification_permission", lambda self: None
    )
    monkeypatch.setattr(
        TextChat, "send_macos_notification", lambda self, title, message: None
    )
    monkeypatch.setattr(TextChat, "show_network_picker", noop_async)
    for ops_cls in (
        ircchat_module.ChannelOperations,
        settings_module.ChannelOperations,
    ):
        monkeypatch.setattr(
            ops_cls, "get_spellcheck_settings", fake_spellcheck_settings
        )
        monkeypatch.setattr(ops_cls, "get_logging_settings", fake_logging_settings)
        monkeypatch.setattr(ops_cls, "get_sidebar_color", fake_sidebar_color)
        monkeypatch.setattr(ops_cls, "get_servers", fake_servers)
        monkeypatch.setattr(ops_cls, "get_server_info", fake_server_info)
    monkeypatch.setattr(
        settings_module,
        "load_channels",
        lambda server_id=None: asyncio.sleep(0, result=["#alpha", "#beta"]),
    )

    async def scenario():
        app = TextChat()
        app.irc_client = SimpleNamespace(
            nickname="admin",
            connection=SimpleNamespace(
                privmsg=lambda target, msg: sent_messages.append((target, msg))
            ),
            stop=lambda: None,
        )
        async with app.run_test(size=(100, 40)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            await app._ensure_channel_tab("#beta")

            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            chat_input = app.get_screen("irc", IRCScreen).query_one(
                "#chat-input", ChatInput
            )
            chat_input.value = "my draft"
            await pilot.pause()
            assert app.tab_drafts["alpha"] == "my draft"

            # Open Settings (which populates znc_username='admin') and submit a settings input.
            await pilot.press("ctrl+s")
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)

            znc_input = app.screen.query_one("#znc_username", Input)
            znc_input.focus()
            await znc_input.action_submit()
            await pilot.pause()
            assert sent_messages == []

            # Return to IRC and switch tabs; draft must still be 'my draft', not 'admin'.
            await pilot.press("ctrl+h")
            await pilot.pause()
            tabbed.active = "beta"
            await pilot.pause()
            tabbed.active = "alpha"
            await pilot.pause()

            assert app.tab_drafts["alpha"] == "my draft"
            assert chat_input.value == "my draft"

    asyncio.run(scenario())

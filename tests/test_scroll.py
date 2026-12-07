import asyncio
from types import SimpleNamespace

import pytest
import textchat.ircchat as ircchat_module
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textual.widgets import TabbedContent


class FakeConnection:
    def __init__(self):
        self.messages = []
        self.actions = []

    def privmsg(self, target, message):
        self.messages.append((target, message))

    def action(self, target, action):
        self.actions.append((target, action))


def _prepare_test_app(monkeypatch):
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

    app = TextChat()
    app.irc_client = SimpleNamespace(
        nickname="me",
        connection=FakeConnection(),
    )
    return app


async def _setup_two_channels_scrolled_up(app, pilot):
    await app.push_screen("irc")
    await pilot.pause()
    await app._ensure_channel_tab("#alpha")
    await app._ensure_channel_tab("#beta")
    tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
    tabbed.active = "alpha"
    await pilot.pause()

    for index in range(40):
        app.irc_message("12:00", "#alpha", "alice", f"message {index}", None)
        app.irc_message("12:00", "#beta", "bob", f"beta message {index}", None)
    await pilot.pause()

    tabbed.scroll_to(y=5, animate=False, force=True)
    await pilot.pause()
    return tabbed


def test_incoming_messages_do_not_scroll_active_tab(monkeypatch):
    async def scenario():
        app = _prepare_test_app(monkeypatch)
        async with app.run_test(size=(80, 20)) as pilot:
            tabbed = await _setup_two_channels_scrolled_up(app, pilot)
            assert tabbed.active_pane.id == "alpha"
            assert tabbed.scroll_y == 5
            assert tabbed.max_scroll_y > 5

            # Incoming message in an unfocused channel should not scroll #alpha.
            app.irc_message("12:01", "#beta", "bob", "new unfocused chat", None)
            await pilot.pause()
            assert tabbed.scroll_y == 5

            # Incoming message and action in the active channel should not scroll either.
            app.irc_message("12:01", "#alpha", "alice", "new active chat", None)
            app.irc_action("12:01", "#alpha", "alice", "waves")
            await pilot.pause()
            assert tabbed.scroll_y == 5

            # Highlight in an unfocused channel should not scroll #alpha.
            app.irc_message("12:01", "#beta", "bob", "hey me, look here", None)
            app.irc_action("12:01", "#beta", "bob", "pings me")
            await pilot.pause()
            assert tabbed.scroll_y == 5

            # Incoming private message and action should not scroll #alpha.
            await app.received_private_message("12:01", "carol", "hey", None)
            await app.received_private_action("12:01", "carol", "knocks")
            await pilot.pause()
            assert tabbed.active_pane.id == "alpha"
            assert tabbed.scroll_y == 5

    asyncio.run(scenario())


def test_highlight_in_active_channel_scrolls_to_bottom(monkeypatch):
    async def scenario():
        app = _prepare_test_app(monkeypatch)
        async with app.run_test(size=(80, 20)) as pilot:
            tabbed = await _setup_two_channels_scrolled_up(app, pilot)
            assert tabbed.active_pane.id == "alpha"
            assert tabbed.scroll_y == 5

            app.irc_message("12:01", "#alpha", "alice", "hey me!", None)
            await pilot.pause()
            assert tabbed.scroll_y == pytest.approx(tabbed.max_scroll_y)

            tabbed.scroll_to(y=5, animate=False, force=True)
            await pilot.pause()
            assert tabbed.scroll_y == 5

            app.irc_action("12:01", "#alpha", "alice", "waves at me")
            await pilot.pause()
            assert tabbed.scroll_y == pytest.approx(tabbed.max_scroll_y)

    asyncio.run(scenario())


def test_sending_message_or_action_scrolls_active_tab_to_bottom(monkeypatch):
    async def scenario():
        app = _prepare_test_app(monkeypatch)
        async with app.run_test(size=(80, 20)) as pilot:
            tabbed = await _setup_two_channels_scrolled_up(app, pilot)
            assert tabbed.scroll_y == 5

            await app._send_plain_message("hello channel")
            await pilot.pause()
            assert tabbed.scroll_y == pytest.approx(tabbed.max_scroll_y)

            tabbed.scroll_to(y=5, animate=False, force=True)
            await pilot.pause()
            assert tabbed.scroll_y == 5

            await app._send_action("cheers")
            await pilot.pause()
            assert tabbed.scroll_y == pytest.approx(tabbed.max_scroll_y)

    asyncio.run(scenario())


def test_sending_private_message_scrolls_pm_tab_to_bottom(monkeypatch):
    async def scenario():
        app = _prepare_test_app(monkeypatch)
        async with app.run_test(size=(80, 20)) as pilot:
            tabbed = await _setup_two_channels_scrolled_up(app, pilot)
            for index in range(40):
                await app.received_private_message(
                    "12:00", "carol", f"pm {index}", None
                )
            await pilot.pause()

            tabbed.active = "carol"
            await pilot.pause()
            tabbed.scroll_to(y=5, animate=False, force=True)
            await pilot.pause()
            assert tabbed.scroll_y == 5

            await app.display_sent_private_message("carol", "reply")
            await pilot.pause()
            assert tabbed.active_pane.id == "carol"
            assert tabbed.scroll_y == pytest.approx(tabbed.max_scroll_y)

    asyncio.run(scenario())

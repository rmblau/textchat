import asyncio
from types import SimpleNamespace

import textchat.db.base as db_base
import textchat.db.db as db_module
import textchat.ircchat as ircchat_module
import textchat.screens.settings as settings_module
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from textchat.db.db import ChannelOperations
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.screens.settings import SettingsScreen
from textchat.widgets.chatmessage import ChatMessage
from textual.widgets import Input
from textual.widgets import Static
from textual.widgets import TabbedContent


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
        connection=SimpleNamespace(privmsg=lambda target, msg: None),
    )
    return app


def test_scrollback_caps_default_1000_messages_per_tab_in_burst(monkeypatch):
    app = _prepare_test_app(monkeypatch)
    assert app.MAX_SCROLLBACK_MESSAGES == 1000

    async def scenario():
        async with app.run_test(size=(100, 30)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            await app._ensure_channel_tab("#beta")
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            for i in range(1050):
                app.irc_message(
                    "12:00",
                    "#alpha",
                    "alice",
                    f"line-{i}",
                    None,
                    allow_highlight=False,
                )
            for j in range(5):
                app.irc_message(
                    "12:01",
                    "#beta",
                    "bob",
                    f"beta-{j}",
                    None,
                    allow_highlight=False,
                )
            await pilot.pause()

            alpha_msgs = list(tabbed.get_pane("alpha").query(ChatMessage))
            beta_msgs = list(tabbed.get_pane("beta").query(ChatMessage))
            assert len(alpha_msgs) == 1000
            assert "line-50" in str(alpha_msgs[0].render())
            assert "line-1049" in str(alpha_msgs[-1].render())
            assert len(beta_msgs) == 5

    asyncio.run(scenario())


def test_scrollback_pruning_updates_search_matches_and_help(monkeypatch):
    app = _prepare_test_app(monkeypatch)
    app.MAX_SCROLLBACK_MESSAGES = 5

    async def scenario():
        async with app.run_test(size=(100, 30)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            screen = app.get_screen("irc", IRCScreen)
            tabbed = screen.query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            for text in ("deploy 1", "noise", "deploy 2", "more noise", "end"):
                app.irc_message(
                    "12:00", "#alpha", "alice", text, None, allow_highlight=False
                )
            await pilot.pause()

            await pilot.press("ctrl+f")
            await pilot.pause()
            search_input = screen.query_one("#search-input", Input)
            search_input.value = "deploy"
            await pilot.pause()
            assert len(app._search_matches) == 2

            # One new message prunes 'deploy 1' out of the 5-message cap.
            app.irc_message(
                "12:02", "#alpha", "alice", "latest line", None, allow_highlight=False
            )
            await pilot.pause()

            assert len(app._search_matches) == 1
            assert str(screen.query_one("#search-status", Static).content) == "1 of 1"

            # /help also stays bounded by MAX_SCROLLBACK_MESSAGES.
            await app._handle_chat_command("/help")
            await pilot.pause()
            alpha_msgs = list(tabbed.get_pane("alpha").query(ChatMessage))
            assert len(alpha_msgs) == 5

    asyncio.run(scenario())


def test_scrollback_limit_persistence_and_settings_screen(monkeypatch, tmp_path):
    db_path = tmp_path / "scrollback.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    monkeypatch.setattr(db_base, "engine", engine)
    monkeypatch.setattr(db_base, "Session", session_factory)
    monkeypatch.setattr(db_module, "Session", session_factory)
    monkeypatch.setattr(
        TextChat, "request_macos_notification_permission", lambda self: None
    )

    async def noop_async(*args, **kwargs):
        return None

    monkeypatch.setattr(TextChat, "show_network_picker", noop_async)

    async def scenario():
        await db_base.create_table(target_engine=engine)
        ops = ChannelOperations()
        await ops.save_server(
            "Libera", "irc.libera.chat", 6697, "alice", "", False, use_tls=True
        )
        assert await ops.get_scrollback_limit() == 1000

        app = TextChat()
        app.irc_client = SimpleNamespace(
            nickname="alice",
            connection=SimpleNamespace(privmsg=lambda target, msg: None),
            stop=lambda: None,
        )
        notifications = []
        monkeypatch.setattr(app, "notify", lambda msg, **kw: notifications.append(msg))

        async with app.run_test(size=(100, 40)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            for i in range(80):
                app.irc_message(
                    "12:00",
                    "#alpha",
                    "bob",
                    f"line-{i}",
                    None,
                    allow_highlight=False,
                )
            await pilot.pause()
            assert len(list(tabbed.get_pane("alpha").query(ChatMessage))) == 80

            # Open Settings, confirm default 1000 loads, validate bounds, and save 50.
            await pilot.press("ctrl+s")
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)
            limit_input = app.screen.query_one("#scrollback_limit", Input)
            assert limit_input.value == "1000"

            screen_notices = []
            monkeypatch.setattr(
                settings_module.SettingsScreen,
                "notify",
                lambda self, msg, **kw: screen_notices.append(msg),
            )
            limit_input.value = "10"
            await app.screen._save_scrollback_settings()
            assert any("between 50 and 50000" in msg for msg in screen_notices)
            assert app.MAX_SCROLLBACK_MESSAGES == 1000

            limit_input.value = "50"
            await app.screen._save_scrollback_settings()
            await pilot.pause()

            assert app.MAX_SCROLLBACK_MESSAGES == 50
            assert await ops.get_scrollback_limit() == 50

            alpha_msgs = list(tabbed.get_pane("alpha").query(ChatMessage))
            assert len(alpha_msgs) == 50
            assert "line-30" in str(alpha_msgs[0].render())
            assert "line-79" in str(alpha_msgs[-1].render())

        await engine.dispose()

    asyncio.run(scenario())

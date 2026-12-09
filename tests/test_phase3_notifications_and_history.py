import asyncio
import sys
from types import SimpleNamespace

import textchat.db.base as db_base
import textchat.db.db as db_module
import textchat.ircchat as ircchat_module
import textchat.notifications as notifications_module
from irc.client import NickMask
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from textchat.client import IRCApp
from textchat.db.db import ChannelOperations
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.screens.settings import SettingsScreen
from textchat.utils.chatlog import ChatLogger
from textchat.utils.irc_formatting import MessageFormattingMixin
from textchat.utils.irc_message import mentions_highlight
from textchat.widgets.chatmessage import ChatMessage
from textual.widgets import Checkbox
from textual.widgets import Input
from textual.widgets import Select
from textual.widgets import TabbedContent


class FakeConnection:
    def __init__(self, nickname="alice"):
        self.nickname = nickname

    def is_connected(self):
        return True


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
        return [
            SimpleNamespace(
                id=1,
                profile_name="Example",
                connection_address="irc.example.test",
            )
        ]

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


def test_notification_and_chat_behavior_settings_persist_and_apply(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "phase3.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    monkeypatch.setattr(db_base, "engine", engine)
    monkeypatch.setattr(db_base, "Session", session_factory)
    monkeypatch.setattr(db_module, "Session", session_factory)
    monkeypatch.setattr(
        TextChat, "request_macos_notification_permission", lambda self: None
    )
    monkeypatch.setattr(
        TextChat, "send_macos_notification", lambda self, title, message: None
    )

    async def scenario():
        await db_base.create_table()
        ops = ChannelOperations()
        assert await ops.get_notification_settings() == {
            "desktop_enabled": True,
            "bell_enabled": False,
            "highlight_words": [],
        }
        assert await ops.get_chat_behavior_settings() == {
            "hide_join_part_quit": False,
            "timestamp_format": "%H:%M",
            "log_backfill_lines": 0,
        }

        app = TextChat()
        async with app.run_test(size=(100, 45)) as pilot:
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)

            app.screen.query_one("#desktop_notifications", Checkbox).value = False
            app.screen.query_one("#bell_on_highlight", Checkbox).value = True
            app.screen.query_one("#highlight_words", Input).value = "deploy, urgent"
            save_notif = app.screen.query_one("#save-notifications")
            save_notif.scroll_visible(animate=False)
            await pilot.pause()
            await pilot.click("#save-notifications")
            await pilot.pause()

            assert app.notification_settings == {
                "desktop_enabled": False,
                "bell_enabled": True,
                "highlight_words": ["deploy", "urgent"],
            }
            assert await ops.get_notification_settings() == app.notification_settings

            app.screen.query_one("#hide_join_part_quit", Checkbox).value = True
            app.screen.query_one("#timestamp_format", Select).value = "%H:%M:%S"
            app.screen.query_one("#log_backfill_lines", Input).value = "25"
            save_behavior = app.screen.query_one("#save-chat-behavior")
            save_behavior.scroll_visible(animate=False)
            await pilot.pause()
            await pilot.click("#save-chat-behavior")
            await pilot.pause()

            assert app.chat_behavior_settings == {
                "hide_join_part_quit": True,
                "timestamp_format": "%H:%M:%S",
                "log_backfill_lines": 25,
            }
            assert await ops.get_chat_behavior_settings() == app.chat_behavior_settings

        await engine.dispose()

    asyncio.run(scenario())


def test_highlight_words_bell_and_linux_notifications(monkeypatch):
    assert mentions_highlight("alice", "Server deploy starting", ["deploy"])
    assert not mentions_highlight("alice", "redeployed", ["deploy"])

    app, client = _prepare_app(monkeypatch)
    bells = []
    desktop_calls = []
    monkeypatch.setattr(app, "bell", lambda: bells.append(True))
    monkeypatch.setattr(
        app,
        "send_macos_notification",
        lambda title, message: desktop_calls.append((title, message)),
    )

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#ops")
            app.notification_settings = {
                "desktop_enabled": False,
                "bell_enabled": True,
                "highlight_words": ["deploy"],
            }

            client.on_pubmsg(
                None,
                SimpleNamespace(
                    source=NickMask("bob!u@h"),
                    target="#ops",
                    arguments=["deploy finished"],
                    tags=[],
                ),
            )
            await pilot.pause()

            assert bells == [True]
            assert desktop_calls == []
            msgs = list(
                app.get_screen("irc", IRCScreen)
                .query_one(TabbedContent)
                .get_pane("ops")
                .query(ChatMessage)
            )
            assert len(msgs) == 1
            assert msgs[0].has_class("highlight")

        # Linux notify-send dispatch test.
        launched = []

        class FakeProc:
            async def wait(self):
                return 0

        async def fake_exec(*args, **kwargs):
            launched.append(args)
            return FakeProc()

        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(
            notifications_module.shutil, "which", lambda cmd: "/usr/bin/notify-send"
        )
        monkeypatch.setattr(
            notifications_module.asyncio, "create_subprocess_exec", fake_exec
        )
        await notifications_module.send_desktop_notification("#ops", "deploy!")
        assert launched == [
            ("/usr/bin/notify-send", "--app-name=TextChat", "#ops", "deploy!")
        ]

    asyncio.run(scenario())


def test_hide_join_part_quit_and_custom_timestamps(monkeypatch):
    # Ensure MESSAGE_PREFIX_PATTERN handles seconds and 12h formats cleanly.
    sec_text = MessageFormattingMixin._message_text("12:34:56 <bob> hello")
    ampm_text = MessageFormattingMixin._message_text("12:34 PM <bob> hello")
    assert any(
        span.style and getattr(span.style, "meta", {}).get("pm") == "bob"
        for span in sec_text.spans
    )
    assert any(
        span.style and getattr(span.style, "meta", {}).get("pm") == "bob"
        for span in ampm_text.spans
    )

    app, client = _prepare_app(monkeypatch)

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            app.chat_behavior_settings = {
                "hide_join_part_quit": True,
                "timestamp_format": "%H:%M:%S",
                "log_backfill_lines": 0,
            }

            client.on_join(
                None,
                SimpleNamespace(
                    source=NickMask("bob!u@h"),
                    target="#alpha",
                    arguments=[],
                    tags=[],
                ),
            )
            client.on_pubmsg(
                None,
                SimpleNamespace(
                    source=NickMask("bob!u@h"),
                    target="#alpha",
                    arguments=["real message"],
                    tags=[{"key": "time", "value": "2026-12-07T15:04:05"}],
                ),
            )
            client.on_nick(
                None,
                SimpleNamespace(
                    source=NickMask("bob!u@h"),
                    target="bobby",
                    arguments=[],
                    tags=[],
                ),
            )
            client.on_part(
                None,
                SimpleNamespace(
                    source=NickMask("bobby!u@h"),
                    target="#alpha",
                    arguments=["bye"],
                    tags=[],
                ),
            )
            await pilot.pause()

            # Roster still stayed accurate despite hidden chatter.
            assert "bobby" not in client.channel_users.get("#alpha", set())
            msgs = [
                str(m.render())
                for m in app.get_screen("irc", IRCScreen)
                .query_one(TabbedContent)
                .get_pane("alpha")
                .query(ChatMessage)
            ]
            assert len(msgs) == 1
            assert "15:04:05 <bob> real message" in msgs[0]

    asyncio.run(scenario())


def test_unread_marker_lifecycle_and_log_tail_backfill(monkeypatch, tmp_path):
    app, client = _prepare_app(monkeypatch)

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()

            # Seed saved log for #history before opening its tab.
            app.chat_logger = ChatLogger(enabled=True, directory=tmp_path)
            app.active_network_name = "libera"
            app.chat_logger.log_message("libera", "#history", "11:00 <old> line one")
            app.chat_logger.log_message("libera", "#history", "11:01 <old> line two")
            app.chat_behavior_settings = {
                "hide_join_part_quit": False,
                "timestamp_format": "%H:%M",
                "log_backfill_lines": 1,
            }

            await app._ensure_channel_tab("#active")
            await app._ensure_channel_tab("#history")
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "active"
            await pilot.pause()

            history_pane = tabbed.get_pane("history")
            history_msgs = [str(m.render()) for m in history_pane.query(ChatMessage)]
            assert history_msgs == ["11:01 <old> line two"]
            # Backfill did not re-append duplicate lines to disk.
            assert app.chat_logger.read_recent_lines(
                "libera", "#history", limit=10
            ) == [
                "11:00 <old> line one",
                "11:01 <old> line two",
            ]

            # Receive an unread message in background tab #history.
            client.on_pubmsg(
                None,
                SimpleNamespace(
                    source=NickMask("bob!u@h"),
                    target="#history",
                    arguments=["fresh unread"],
                    tags=[],
                ),
            )
            await pilot.pause()

            markers = list(history_pane.query(".unread-marker"))
            assert len(markers) == 1

            # Switching INTO #history keeps marker visible for reading.
            tabbed.active = "history"
            await pilot.pause()
            assert len(list(history_pane.query(".unread-marker"))) == 1

            # Switching AWAY clears the stale marker.
            tabbed.active = "active"
            await pilot.pause()
            assert len(list(history_pane.query(".unread-marker"))) == 0

    asyncio.run(scenario())


def test_macos_notification_click_switches_to_notifying_tab(monkeypatch):
    app, client = _prepare_app(monkeypatch)
    sent_notifications = []
    activated_iterm = []

    class FakeNotifier:
        async def send(self, *, title, message, on_clicked=None, **kwargs):
            sent_notifications.append((title, message, on_clicked))

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(notifications_module, "_notifier", FakeNotifier())
    monkeypatch.setattr(notifications_module, "iterm2_is_foreground", lambda: False)
    monkeypatch.setattr(
        notifications_module,
        "activate_iterm2",
        lambda: activated_iterm.append(True),
    )

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#active")
            await app._ensure_channel_tab("#ops")
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "active"
            await pilot.pause()

            # Highlight in #ops triggers macOS notification with click callback.
            client.on_pubmsg(
                None,
                SimpleNamespace(
                    source=NickMask("bob!u@h"),
                    target="#ops",
                    arguments=["alice: look at this"],
                    tags=[],
                ),
            )
            await pilot.pause()
            assert len(sent_notifications) == 1
            title, _, on_clicked = sent_notifications[0]
            assert title == "#ops"
            assert callable(on_clicked)

            # Private message from carol triggers notification with click callback.
            client.on_privmsg(
                None,
                SimpleNamespace(
                    source=NickMask("carol!u@h"),
                    target="alice",
                    arguments=["ping me"],
                    tags=[],
                ),
            )
            await pilot.pause()
            assert len(sent_notifications) == 2
            pm_title, _, pm_clicked = sent_notifications[1]
            assert pm_title == "Private Message"
            assert callable(pm_clicked)

            # Clicking #ops notification while already on #active keeps tabs/messages intact.
            ops_click_tabbed_before = app.screen
            on_clicked()
            await pilot.pause()
            assert app.screen is ops_click_tabbed_before
            assert tabbed.active == "ops"
            assert "alice: look at this" in "\n".join(
                str(m.render()) for m in tabbed.get_pane("ops").query(ChatMessage)
            )

            # Clicking PM notification while SettingsScreen is open pops back to irc_screen & selects carol.
            app.action_open_settings()
            await pilot.pause()
            pm_clicked()
            await pilot.pause()
            assert app.screen is ops_click_tabbed_before
            assert tabbed.active == "carol"
            assert "ping me" in "\n".join(
                str(m.render()) for m in tabbed.get_pane("carol").query(ChatMessage)
            )
            assert len(activated_iterm) == 2

    asyncio.run(scenario())

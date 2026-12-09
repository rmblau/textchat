import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import textchat.db.base as db_base
import textchat.db.db as db_module
import textchat.ircchat as ircchat_module
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from textchat.db.db import ChannelOperations
from textchat.ircchat import TextChat
from textchat.screens.directory_picker import DirectoryPickerScreen
from textchat.screens.directory_picker import FolderTree
from textchat.screens.directory_picker import resolve_existing_directory
from textchat.screens.settings import SettingsScreen
from textchat.utils.chatlog import ChatLogger
from textchat.utils.chatlog import sanitize_log_segment
from textual.widgets import DirectoryTree
from textual.widgets import Input


def test_chat_logger_writes_and_reads_sanitized_logs(tmp_path):
    logger = ChatLogger(enabled=True, directory=tmp_path)
    day_one = datetime(2026, 12, 5, 10, 0)
    day_two = datetime(2026, 12, 6, 11, 30)

    logger.log_message("Libera/Net", "#Python", "10:00 <alice> one", when=day_one)
    logger.log_message("Libera/Net", "#Python", "11:30 <bob> two\nline", when=day_two)
    logger.log_message("Libera/Net", "#Python", "11:31 <carol> three", when=day_two)

    expected_dir = tmp_path / "libera_net" / "#python"
    assert (expected_dir / "2026-12-05.log").read_text(
        encoding="utf-8"
    ) == "10:00 <alice> one\n"
    assert (expected_dir / "2026-12-06.log").read_text(encoding="utf-8") == (
        "11:30 <bob> two line\n11:31 <carol> three\n"
    )

    assert logger.read_recent_lines("Libera/Net", "#Python", limit=2) == [
        "11:30 <bob> two line",
        "11:31 <carol> three",
    ]
    assert sanitize_log_segment("..", fallback="default") == "default"
    assert sanitize_log_segment("../..", fallback="default") == "_"


def test_chat_logger_skips_writing_when_disabled(tmp_path):
    logger = ChatLogger(enabled=False, directory=tmp_path)

    result = logger.log_message("libera", "#python", "12:00 <alice> hi")

    assert result is None
    assert list(tmp_path.iterdir()) == []


def test_logging_settings_round_trip_and_settings_screen(monkeypatch, tmp_path):
    db_path = tmp_path / "test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", echo=False)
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
        defaults = await ops.get_logging_settings()
        assert defaults["enabled"] is True

        log_dir = tmp_path / "irc-logs"
        app = TextChat()
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            # On empty DB, TextChat opens SettingsScreen automatically.
            assert isinstance(app.screen, SettingsScreen)
            app.screen.query_one("#logging_enabled").value = False
            app.screen.query_one("#logging_directory").value = str(log_dir)
            await app.screen._save_logging_settings()
            await pilot.pause()

            assert app.logging_settings == {
                "enabled": False,
                "directory": str(log_dir),
            }
            assert app.chat_logger.enabled is False
            assert app.chat_logger.directory == log_dir

        saved = await ops.get_logging_settings()
        assert saved == {"enabled": False, "directory": str(log_dir)}
        await engine.dispose()

    asyncio.run(scenario())


def test_textchat_logs_sent_and_received_messages(monkeypatch, tmp_path):
    log_dir = tmp_path / "logs"

    async def noop_async(*args, **kwargs):
        return None

    async def fake_spellcheck_settings(self):
        return {"enabled": False, "delay_ms": 250, "suggestion_limit": 5}

    async def fake_logging_settings(self):
        return {"enabled": True, "directory": str(log_dir)}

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

    async def scenario():
        app = TextChat()
        app.irc_client = SimpleNamespace(
            nickname="me",
            connection=SimpleNamespace(privmsg=lambda target, msg: None),
        )
        async with app.run_test(size=(80, 20)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            app.active_network_name = "Libera"
            await app._ensure_channel_tab("#python")
            app.irc_message("12:00", "#python", "alice", "\x02hello\x02 world", None)
            await app._send_plain_message("hi alice")
            await app.received_private_message("12:01", "bob", "secret", None)
            await pilot.pause()

            channel_lines = app.chat_logger.read_recent_lines("Libera", "#python")
            assert channel_lines[0] == "12:00 <alice> hello world"
            assert channel_lines[1].endswith("<me> hi alice")

            pm_lines = app.chat_logger.read_recent_lines("Libera", "bob")
            assert pm_lines == ["12:01 <bob> secret"]

    asyncio.run(scenario())


def test_settings_logging_directory_picker_selects_and_saves_folder(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "picker.db"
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

    nested_dir = tmp_path / "custom-logs"
    nested_dir.mkdir()
    other_file = tmp_path / "not-a-folder.txt"
    other_file.write_text("ignore me", encoding="utf-8")

    assert resolve_existing_directory(nested_dir / "new" / "child") == nested_dir

    async def scenario():
        await db_base.create_table()
        ops = ChannelOperations()
        await ops.save_logging_settings(True, str(tmp_path / "nonexistent-start"))

        app = TextChat()
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)
            dir_input = app.screen.query_one("#logging_directory", Input)
            initial_val = dir_input.value

            # Open picker via Browse… button and cancel first.
            browse_btn = app.screen.query_one("#browse-log-dir")
            browse_btn.scroll_visible(animate=False)
            await pilot.pause()
            await pilot.click("#browse-log-dir")
            await pilot.pause()
            assert isinstance(app.screen, DirectoryPickerScreen)
            tree = app.screen.query_one("#dir-picker-tree", FolderTree)
            assert Path(tree.path) == tmp_path
            filtered = list(tree.filter_paths([nested_dir, other_file]))
            assert filtered == [nested_dir]

            await pilot.click("#cancel-dir")
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)
            assert dir_input.value == initial_val

            # Re-open picker, select custom folder, and confirm.
            app.screen.query_one("#browse-log-dir").scroll_visible(animate=False)
            await pilot.pause()
            await pilot.click("#browse-log-dir")
            await pilot.pause()
            assert isinstance(app.screen, DirectoryPickerScreen)
            picker_tree = app.screen.query_one("#dir-picker-tree", FolderTree)
            picker_tree.post_message(
                DirectoryTree.DirectorySelected(picker_tree, nested_dir)
            )
            await pilot.pause()
            assert app.screen.query_one("#selected-directory", Input).value == str(
                nested_dir
            )

            await pilot.click("#select-dir")
            await pilot.pause()

            assert isinstance(app.screen, SettingsScreen)
            assert dir_input.value == str(nested_dir)
            assert app.chat_logger.directory == nested_dir
            saved = await ops.get_logging_settings()
            assert saved["directory"] == str(nested_dir)

        await engine.dispose()

    asyncio.run(scenario())

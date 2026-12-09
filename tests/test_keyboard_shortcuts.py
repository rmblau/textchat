import asyncio

import textchat.db.base as db_base
import textchat.db.db as db_module
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from textchat.commands.dispatcher import COMMAND_HELP
from textchat.ircchat import TextChat
from textchat.screens.settings import SettingsScreen
from textchat.screens.shortcuts import KEYBOARD_SHORTCUTS
from textchat.screens.shortcuts import KeyboardShortcutsScreen
from textchat.screens.shortcuts import SlashCommandsScreen
from textual.widgets import DataTable


def test_settings_opens_and_closes_keyboard_shortcuts_modal(monkeypatch, tmp_path):
    db_path = tmp_path / "shortcuts.db"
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

        app = TextChat()
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)

            btn = app.screen.query_one("#view-shortcuts")
            btn.scroll_visible(animate=False)
            await pilot.pause()
            await pilot.click("#view-shortcuts")
            await pilot.pause()

            assert isinstance(app.screen, KeyboardShortcutsScreen)
            table = app.screen.query_one("#shortcuts-table", DataTable)
            assert table.row_count == len(KEYBOARD_SHORTCUTS)

            rows_text = " ".join(
                str(table.get_row_at(i)) for i in range(table.row_count)
            )
            for expected in (
                "Ctrl+S",
                "Ctrl+F",
                "Ctrl+Q",
                "Alt+U",
                "F2",
                "F3",
                "Tab",
                "Up / Down",
            ):
                assert expected in rows_text

            # Close via Escape back to SettingsScreen.
            await pilot.press("escape")
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)

            # Re-open and close via Close button.
            await pilot.click("#view-shortcuts")
            await pilot.pause()
            assert isinstance(app.screen, KeyboardShortcutsScreen)
            await pilot.click("#close-shortcuts")
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)

            # Open Slash Commands Guide modal and verify all COMMAND_HELP entries appear.
            cmd_btn = app.screen.query_one("#view-commands")
            cmd_btn.scroll_visible(animate=False)
            await pilot.pause()
            await pilot.click("#view-commands")
            await pilot.pause()

            assert isinstance(app.screen, SlashCommandsScreen)
            cmd_table = app.screen.query_one("#commands-table", DataTable)
            assert cmd_table.row_count == len(COMMAND_HELP)

            cmd_rows_text = " ".join(
                str(cmd_table.get_row_at(i)) for i in range(cmd_table.row_count)
            )
            for command, _ in COMMAND_HELP:
                assert command in cmd_rows_text

            await pilot.click("#close-commands")
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)

        await engine.dispose()

    asyncio.run(scenario())

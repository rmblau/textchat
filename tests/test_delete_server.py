import asyncio
from types import SimpleNamespace

import textchat.db.base as db_base
import textchat.db.db as db_module
import textchat.screens.settings as settings_module
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from textchat.db.db import ChannelOperations
from textchat.ircchat import TextChat
from textchat.screens.settings import SettingsScreen
from textual.widgets import Button
from textual.widgets import Select


def _bind_temp_db(monkeypatch, tmp_path):
    db_path = tmp_path / "servers.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", echo=False)
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    monkeypatch.setattr(db_base, "engine", engine)
    monkeypatch.setattr(db_base, "Session", session_factory)
    monkeypatch.setattr(db_module, "Session", session_factory)
    monkeypatch.setattr(
        settings_module,
        "create_table",
        lambda: db_base.create_table(target_engine=engine),
    )
    monkeypatch.setattr(
        TextChat, "request_macos_notification_permission", lambda self: None
    )
    monkeypatch.setattr(
        TextChat, "send_macos_notification", lambda self, title, message: None
    )
    return engine


def test_delete_server_removes_channels_and_promotes_remaining_active(
    monkeypatch, tmp_path
):
    engine = _bind_temp_db(monkeypatch, tmp_path)

    async def scenario():
        await db_base.create_table(target_engine=engine)
        ops = ChannelOperations()

        first = await ops.save_server(
            "Libera", "irc.libera.chat", 6697, "alice", "", False, use_tls=True
        )
        second = await ops.save_server(
            "OFTC", "irc.oftc.net", 6697, "alice", "", False, use_tls=True
        )
        await ops.replace_channels(first.id, ["#python"])
        await ops.replace_channels(second.id, ["#debian"])

        assert first.is_active is True
        assert second.is_active is False

        assert await ops.delete_server(first.id) is True
        assert await ops.delete_server(9999) is False

        remaining = await ops.get_servers()
        assert [s.id for s in remaining] == [second.id]
        assert remaining[0].is_active is True
        assert await ops.get_channels(first.id) == []
        assert [c.display_name for c in await ops.get_channels(second.id)] == [
            "#debian"
        ]
        await engine.dispose()

    asyncio.run(scenario())


def test_settings_screen_delete_profile_handles_active_and_last_profile(
    monkeypatch, tmp_path
):
    engine = _bind_temp_db(monkeypatch, tmp_path)

    async def noop_async(*args, **kwargs):
        return None

    monkeypatch.setattr(TextChat, "show_network_picker", noop_async)

    async def scenario():
        await db_base.create_table(target_engine=engine)
        ops = ChannelOperations()
        first = await ops.save_server(
            "Libera", "irc.libera.chat", 6697, "alice", "", False, use_tls=True
        )
        second = await ops.save_server(
            "OFTC", "irc.oftc.net", 6697, "bob", "", False, use_tls=True
        )

        stopped = []
        app = TextChat()
        app.irc_client = SimpleNamespace(stop=lambda: stopped.append(True))

        async with app.run_test(size=(100, 40)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            app.active_server_id = first.id

            await pilot.press("ctrl+s")
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)

            delete_btn = app.screen.query_one("#delete-server", Button)
            assert delete_btn.disabled is False

            # Clicking New server disables Delete because nothing saved is selected.
            await pilot.click("#new-server")
            await pilot.pause()
            assert delete_btn.disabled is True

            # Select and delete the non-active profile (second); active client stays.
            app.screen.query_one("#server-selector", Select).value = second.id
            await pilot.pause()
            assert delete_btn.disabled is False
            await pilot.click("#delete-server")
            await pilot.pause()

            assert stopped == []
            assert app.active_server_id == first.id
            assert app.screen.selected_server_id == first.id

            # Delete the currently active profile; client stops and form clears.
            await pilot.pause(delete_btn.active_effect_duration + 0.05)
            await pilot.click("#delete-server")
            await pilot.pause()

            assert stopped == [True]
            assert app.active_server_id is None
            assert app.irc_client is None
            assert app.screen.selected_server_id is None
            assert delete_btn.disabled is True
            assert await ops.get_servers() == []

        await engine.dispose()

    asyncio.run(scenario())

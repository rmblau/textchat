import asyncio
from types import SimpleNamespace

import textchat.db.base as db_base
import textchat.db.db as db_module
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from textchat.db.db import ChannelOperations
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.screens.settings import SettingsScreen
from textchat.utils.irc_message import sort_channel_users
from textchat.widgets.usertree import UserTree
from textual.widgets import Checkbox
from textual.widgets import TabbedContent


def test_sort_channel_users_alphabetical_vs_role_grouped():
    roster = {
        "zack",
        "+bob",
        "@dave",
        "~erin",
        "%carol",
        "&alex",
        "!frank",
        "amy",
        "@+alice",
    }

    assert sort_channel_users(roster, group_by_role=False) == [
        "&alex",
        "@+alice",
        "amy",
        "+bob",
        "%carol",
        "@dave",
        "~erin",
        "!frank",
        "zack",
    ]

    assert sort_channel_users(roster, group_by_role=True) == [
        "~erin",
        "&alex",
        "@+alice",
        "@dave",
        "!frank",
        "%carol",
        "+bob",
        "amy",
        "zack",
    ]


def test_sort_users_by_role_defaults_disabled_persists_and_updates_sidebar(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "rolesort.db"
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

    async def noop_async(*args, **kwargs):
        return None

    monkeypatch.setattr(TextChat, "show_network_picker", noop_async)

    async def scenario():
        await db_base.create_table(target_engine=engine)
        ops = ChannelOperations()
        await ops.save_server(
            "Libera", "irc.libera.chat", 6697, "alice", "", False, use_tls=True
        )
        assert await ops.get_sort_users_by_role() is False

        app = TextChat()
        app.irc_client = SimpleNamespace(
            nickname="alice",
            connection=SimpleNamespace(privmsg=lambda target, msg: None),
            stop=lambda: None,
        )

        async with app.run_test(size=(100, 40)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            app.add_to_tree(
                "#alpha", {"zack", "+bob", "@dave", "~erin", "%carol", "amy"}
            )
            app.select_sidebar_channel("#alpha", activate_tab=False)
            await pilot.pause()

            user_tree = app.get_screen("irc", IRCScreen).query_one(UserTree)
            assert [str(node.label) for node in user_tree.root.children] == [
                "amy",
                "+bob",
                "%carol",
                "@dave",
                "~erin",
                "zack",
            ]

            await pilot.press("ctrl+s")
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)
            checkbox = app.screen.query_one("#sort_users_by_role", Checkbox)
            assert checkbox.value is False

            checkbox.value = True
            await app.screen._save_appearance_settings()
            await pilot.pause()

            assert app.sort_users_by_role is True
            assert await ops.get_sort_users_by_role() is True
            assert [str(node.label) for node in user_tree.root.children] == [
                "~erin",
                "@dave",
                "%carol",
                "+bob",
                "amy",
                "zack",
            ]

        await engine.dispose()

    asyncio.run(scenario())

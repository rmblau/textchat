import asyncio
from types import SimpleNamespace

import textchat.ircchat as ircchat_module
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.screens.quit import QuitScreen
from textchat.widgets.input import ChatInput
from textual.widgets import Input
from textual.widgets import Static
from textual.widgets import TabbedContent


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

    sent = []
    app = TextChat()
    app.irc_client = SimpleNamespace(
        nickname="me",
        connection=SimpleNamespace(
            privmsg=lambda target, message: sent.append((target, message)),
            action=lambda target, action: sent.append((target, f"/me {action}")),
        ),
        stop=lambda: None,
    )
    return app, sent


def test_input_history_navigation_and_draft_preservation(monkeypatch, tmp_path):
    async def scenario():
        app, sent = _prepare_test_app(monkeypatch, tmp_path)
        async with app.run_test(size=(90, 24)) as pilot:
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
            chat_input.focus()

            for text in ("first msg", "first msg", "/me waves", "second msg"):
                chat_input.value = text
                await chat_input.action_submit()
                await pilot.pause()

            assert sent == [
                ("#alpha", "first msg"),
                ("#alpha", "first msg"),
                ("#alpha", "/me waves"),
                ("#alpha", "second msg"),
            ]

            # Stash an in-progress draft, cycle Up/Up/Down/Down.
            chat_input.value = "wip draft"
            await pilot.pause()

            await pilot.press("up")
            await pilot.pause()
            assert chat_input.value == "second msg"

            await pilot.press("up")
            await pilot.pause()
            assert chat_input.value == "/me waves"

            await pilot.press("up")
            await pilot.pause()
            assert chat_input.value == "first msg"

            # Pressing up at the oldest entry stays at oldest.
            await pilot.press("up")
            await pilot.pause()
            assert chat_input.value == "first msg"

            await pilot.press("down")
            await pilot.pause()
            assert chat_input.value == "/me waves"

            await pilot.press("down")
            await pilot.pause()
            assert chat_input.value == "second msg"

            # Moving past the newest entry restores the stashed draft.
            await pilot.press("down")
            await pilot.pause()
            assert chat_input.value == "wip draft"

            # Switching tabs resets history navigation cleanly.
            await pilot.press("up")
            await pilot.pause()
            assert chat_input.value == "second msg"
            tabbed.active = "beta"
            await pilot.pause()
            assert chat_input.value == ""
            assert chat_input._history_index is None

    asyncio.run(scenario())


def test_channel_search_highlights_navigates_and_closes(monkeypatch, tmp_path):
    async def scenario():
        app, _ = _prepare_test_app(monkeypatch, tmp_path)
        async with app.run_test(size=(100, 26)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            await app._ensure_channel_tab("#beta")
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            for i in range(40):
                body = f"deploy step {i}" if i in (2, 18, 35) else f"chatter {i}"
                app.irc_message("12:00", "#alpha", "alice", body, None)
            app.irc_message("12:01", "#beta", "bob", "deploy in beta", None)
            await pilot.pause()

            screen = app.get_screen("irc", IRCScreen)
            chat_input = screen.query_one("#chat-input", ChatInput)
            chat_input.value = "keep my draft"
            await pilot.pause()

            # Open search with Ctrl+F.
            await pilot.press("ctrl+f")
            await pilot.pause()
            search_bar = screen.query_one("#search-bar")
            search_input = screen.query_one("#search-input", Input)
            status = screen.query_one("#search-status", Static)
            assert search_bar.has_class("visible")
            assert app.focused is search_input

            # Type search query and verify matches + scroll.
            search_input.value = "DEPLOY"
            await pilot.pause()
            alpha_matches = list(tabbed.get_pane("alpha").query(".search-match"))
            assert len(alpha_matches) == 3
            assert list(tabbed.get_pane("beta").query(".search-match")) == []
            assert status.content == "3 of 3"
            assert alpha_matches[2].has_class("search-current")

            # Pressing Enter / Next wraps to 1 of 3 and scrolls near top match.
            await pilot.press("enter")
            await pilot.pause()
            assert status.content == "1 of 3"
            assert alpha_matches[0].has_class("search-current")
            assert tabbed.scroll_y < 10

            # Clicking Prev wraps back to 3 of 3.
            await pilot.click("#search-prev")
            await pilot.pause()
            assert status.content == "3 of 3"
            assert alpha_matches[2].has_class("search-current")

            # Switching to #beta updates search results for #beta.
            tabbed.active = "beta"
            await pilot.pause()
            assert status.content == "1 of 1"
            assert len(list(tabbed.get_pane("beta").query(".search-match"))) == 1

            # Query with no matches shows 'No matches'.
            search_input.value = "nonexistent"
            await pilot.pause()
            assert status.content == "No matches"

            # Escape on QuitScreen closes QuitScreen first, not search bar.
            await pilot.press("ctrl+q")
            await pilot.pause()
            assert isinstance(app.screen, QuitScreen)
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, QuitScreen)
            assert search_bar.has_class("visible")

            # Escape on IRCScreen closes search bar, clears highlights, focuses chat input.
            await pilot.press("escape")
            await pilot.pause()
            assert not search_bar.has_class("visible")
            assert list(screen.query(".search-match, .search-current")) == []
            assert app.focused is chat_input
            assert app.tab_drafts["alpha"] == "keep my draft"

    asyncio.run(scenario())

import asyncio
import subprocess
from types import SimpleNamespace

import textchat.ircchat as ircchat_module
import textchat.utils.clipboard as clipboard_module
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.widgets.chatmessage import ChatMessage
from textchat.widgets.input import ChatInput
from textual import events


def _prepare_test_app(monkeypatch, system_clipboard):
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

    def fake_copy(text: str) -> bool:
        system_clipboard["text"] = text
        return True

    def fake_read() -> str | None:
        return system_clipboard["text"]

    monkeypatch.setattr(ircchat_module, "copy_to_system_clipboard", fake_copy)
    monkeypatch.setattr(ircchat_module, "read_from_system_clipboard", fake_read)

    app = TextChat()
    app.irc_client = SimpleNamespace(nickname="me", connection=SimpleNamespace())
    return app


def test_clipboard_utility_uses_pbcopy_and_pbpaste_on_macos(monkeypatch):
    calls = []

    monkeypatch.setattr(clipboard_module.sys, "platform", "darwin")
    monkeypatch.setattr(
        clipboard_module.shutil, "which", lambda name: f"/usr/bin/{name}"
    )

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        if command == ["pbpaste"]:
            return SimpleNamespace(stdout="from macos")
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(clipboard_module.subprocess, "run", fake_run)

    assert clipboard_module.copy_to_system_clipboard("hello") is True
    assert calls[0][0] == ["pbcopy"]
    assert calls[0][1]["input"] == "hello"

    assert clipboard_module.read_from_system_clipboard() == "from macos"
    assert calls[1][0] == ["pbpaste"]


def test_clipboard_utility_falls_back_across_linux_tools(monkeypatch):
    monkeypatch.setattr(clipboard_module.sys, "platform", "linux")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(
        clipboard_module.shutil,
        "which",
        lambda name: "/usr/bin/xsel" if name == "xsel" else None,
    )

    def fake_run(command, **kwargs):
        if command == ["xsel", "--clipboard", "--output"]:
            return SimpleNamespace(stdout="from xsel")
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(clipboard_module.subprocess, "run", fake_run)

    assert clipboard_module.copy_to_system_clipboard("hello") is False
    assert clipboard_module.read_from_system_clipboard() == "from xsel"


def test_app_clipboard_falls_back_to_local_buffer_when_system_unavailable(monkeypatch):
    system_clipboard = {"text": None}
    app = _prepare_test_app(monkeypatch, system_clipboard)
    monkeypatch.setattr(ircchat_module, "copy_to_system_clipboard", lambda text: False)

    app.copy_to_clipboard("local fallback")
    assert app.clipboard == "local fallback"


def test_copy_selected_chat_message_and_paste_into_input(monkeypatch):
    system_clipboard = {"text": None}

    async def scenario():
        app = _prepare_test_app(monkeypatch, system_clipboard)
        async with app.run_test(size=(80, 20)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            app.irc_message("12:00", "#alpha", "alice", "hello world from irc", None)
            await pilot.pause()

            screen = app.get_screen("irc", IRCScreen)
            chat_input = screen.query_one(ChatInput)
            chat_input.focus()
            await pilot.pause()

            message_widget = screen.query(ChatMessage).first()
            region = message_widget.region
            await pilot.mouse_down(offset=(region.x + 14, region.y))
            await pilot.hover(offset=(region.x + 25, region.y))
            await pilot.mouse_up(offset=(region.x + 25, region.y))
            await pilot.pause()

            await pilot.press("ctrl+c")
            await pilot.pause()
            assert system_clipboard["text"] == "hello world "

            # Replace system clipboard externally, then paste via Ctrl+V and Super+V.
            system_clipboard["text"] = "https://example.test\n"
            await pilot.press("ctrl+v")
            await pilot.pause()
            assert chat_input.value == "https://example.test"

            chat_input.value = ""
            system_clipboard["text"] = "line one\nline two\n"
            await pilot.press("super+v")
            await pilot.pause()
            assert chat_input.value == "line one line two"

    asyncio.run(scenario())


def test_ctrl_shift_copy_cut_and_bracketed_paste_in_chat_input(monkeypatch):
    system_clipboard = {"text": None}

    async def scenario():
        app = _prepare_test_app(monkeypatch, system_clipboard)
        async with app.run_test(size=(80, 20)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            screen = app.get_screen("irc", IRCScreen)
            chat_input = screen.query_one(ChatInput)
            chat_input.focus()
            chat_input.value = "hello world"
            chat_input.cursor_position = len("hello world")
            await pilot.pause()

            await pilot.press("ctrl+shift+a")
            await pilot.press("ctrl+shift+c")
            await pilot.pause()
            assert system_clipboard["text"] == "hello world"

            await pilot.press("super+x")
            await pilot.pause()
            assert chat_input.value == ""
            assert system_clipboard["text"] == "hello world"

            chat_input.post_message(events.Paste("first line\r\nsecond line\n"))
            await pilot.pause()
            assert chat_input.value == "first line second line"

    asyncio.run(scenario())

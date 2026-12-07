import asyncio
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import textchat.ircchat as ircchat_module
from textchat.client import IRCApp
from textchat.ircchat import TextChat
from textchat.screens.quit import QuitScreen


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
    return TextChat()


def test_ctrl_q_opens_quit_dialog_and_escape_cancels(monkeypatch):
    async def scenario():
        app = _prepare_test_app(monkeypatch)
        stopped = []
        app.irc_client = SimpleNamespace(stop=lambda: stopped.append(True))

        async with app.run_test(size=(80, 20)) as pilot:
            await pilot.pause()
            await pilot.press("ctrl+q")
            await pilot.pause()
            assert isinstance(app.screen, QuitScreen)

            # Pressing Ctrl+Q again should not stack another QuitScreen.
            await pilot.press("ctrl+q")
            await pilot.pause()
            assert sum(isinstance(s, QuitScreen) for s in app.screen_stack) == 1

            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, QuitScreen)
            assert stopped == []

            # Confirming Quit stops the IRC client and exits.
            await pilot.press("ctrl+q")
            await pilot.pause()
            await pilot.click("#quit")
            await pilot.pause()

        assert stopped

    asyncio.run(scenario())


def test_unmount_stops_irc_client_even_on_direct_exit(monkeypatch):
    async def scenario():
        app = _prepare_test_app(monkeypatch)
        stopped = []
        app.irc_client = SimpleNamespace(stop=lambda: stopped.append(True))

        async with app.run_test(size=(80, 20)) as pilot:
            await pilot.pause()
            app.exit()
            await pilot.pause()

        assert stopped == [True]

    asyncio.run(scenario())


def test_irc_client_stop_disconnects_on_reactor_thread_without_hanging():
    app_stub = SimpleNamespace(notify=lambda *a, **k: None)
    client = IRCApp(
        app=app_stub,
        server_list=[("irc.example.test", 6667)],
        nickname="tester",
        realname="Test User",
        channels=["#python"],
    )

    events_log = []
    connected_gate = threading.Event()

    class FakeConnection:
        def __init__(self):
            self._connected = True

        def is_connected(self):
            return self._connected

        def join(self, channel):
            events_log.append(("join", channel))

        def disconnect(self, message=""):
            events_log.append(("disconnect", message, threading.current_thread().name))
            self._connected = False

        def get_nickname(self):
            return "tester"

    fake_conn = FakeConnection()
    client.connection = fake_conn

    def fake_start():
        client.on_welcome(fake_conn, SimpleNamespace(target="tester"))
        connected_gate.set()
        while client._running and not client._stop_event.is_set():
            client._stop_event.wait(0.05)

    client.start = fake_start

    started = time.monotonic()
    client.start_event_loop()
    assert connected_gate.wait(timeout=1.0)
    # on_welcome must not block for 7 seconds on the reactor thread.
    assert time.monotonic() - started < 1.0

    # Simulate an incoming event after stop begins; it must be ignored.
    client._stopping = False
    stop_started = time.monotonic()
    client.stop()
    elapsed = time.monotonic() - stop_started

    assert elapsed < 1.0
    assert not client._thread.is_alive()
    assert client._thread.daemon is True
    assert client._welcome_timer is None
    assert ("join", "#python") in events_log
    assert ("disconnect", "Textchat exiting", "irc-reactor") in events_log

    # _dispatcher drops events once stopping.
    called = []
    client.on_pubmsg = lambda conn, ev: called.append(ev)
    client._dispatcher(fake_conn, SimpleNamespace(type="pubmsg"))
    assert called == []


def test_process_exits_immediately_after_quit_with_active_irc_thread():
    code = """
import asyncio, time
from types import SimpleNamespace
import textchat.ircchat as ircchat_module
from textchat.client import IRCApp
from textchat.ircchat import TextChat

async def noop(*a, **kw): return None
ircchat_module.create_table = noop
TextChat.request_macos_notification_permission = lambda self: None
TextChat.show_network_picker = noop
ircchat_module.ChannelOperations.get_spellcheck_settings = lambda self: noop()
ircchat_module.ChannelOperations.get_logging_settings = lambda self: asyncio.sleep(0, result={"enabled": False, "directory": "/tmp/textchat-test-logs"})
ircchat_module.ChannelOperations.get_sidebar_color = lambda self: asyncio.sleep(0, result="green")
ircchat_module.ChannelOperations.get_servers = lambda self: asyncio.sleep(0, result=[SimpleNamespace(id=1)])

app = TextChat()
client = IRCApp(app, [("irc.example.test", 6667)], "tester", "Test User")
client.start = lambda: client._stop_event.wait(30.0)
app.irc_client = client
client.start_event_loop()

async def auto_pilot(pilot):
    await pilot.pause()
    await pilot.press("ctrl+q")
    await pilot.pause()
    await pilot.click("#quit")

app.run(headless=True, auto_pilot=auto_pilot)
"""
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out, err = proc.communicate(timeout=5)
    assert proc.returncode == 0, f"stderr: {err}"

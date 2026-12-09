import asyncio
import threading
from types import SimpleNamespace

import textchat.ircchat as ircchat_module
from textchat.client import IRCApp
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.widgets.chatmessage import ChatMessage
from textchat.widgets.input import ChatInput
from textual.widgets import Button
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
        return [
            SimpleNamespace(
                id=1,
                profile_name="Libera",
                connection_address="irc.libera.chat",
                server_address="irc.libera.chat",
                port=6697,
                nickname="tester",
                password=None,
                znc_username=None,
                znc_network=None,
                use_tls=True,
                sasl_login=False,
            )
        ]

    async def fake_get_server_info(self, server_id=None):
        servers = await fake_servers(self)
        return servers[0]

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
    monkeypatch.setattr(
        ircchat_module.ChannelOperations,
        "get_server_info",
        fake_get_server_info,
    )
    monkeypatch.setattr(
        ircchat_module.ChannelOperations,
        "set_active_server",
        noop_async,
    )
    monkeypatch.setattr(
        ircchat_module,
        "load_channels",
        lambda server_id=None: asyncio.sleep(0, result=["#alpha", "#beta"]),
    )

    return TextChat()


def test_unexpected_disconnect_kills_socket_and_notifies_app():
    lost_reasons = []
    lost_gate = threading.Event()

    def on_lost(reason):
        lost_reasons.append(reason)
        lost_gate.set()

    app_stub = SimpleNamespace(
        notify=lambda *a, **k: None,
        handle_connection_lost=on_lost,
    )
    client = IRCApp(
        app=app_stub,
        server_list=[("irc.example.test", 6667)],
        nickname="tester",
        realname="Test User",
        ping_interval=0.05,
        ping_timeout=0.05,
    )

    class FakeSocket:
        def __init__(self):
            self.closed = False
            self.shutdown_calls = 0

        def settimeout(self, timeout):
            pass

        def shutdown(self, how):
            self.shutdown_calls += 1

        def close(self):
            self.closed = True

    class FakeConnection:
        def __init__(self):
            self.connected = True
            self.socket = FakeSocket()
            self.pings = []

        def is_connected(self):
            return getattr(self, "connected", False)

        def ping(self, target):
            self.pings.append(target)

    fake_sock = FakeSocket()
    fake_conn = FakeConnection()
    fake_conn.socket = fake_sock
    client.connection = fake_conn
    client.connect = lambda **opts: None
    client.reactor.process_once = lambda timeout=0.1: client._stop_event.wait(0.02)

    client.start_event_loop()
    assert lost_gate.wait(timeout=2.0)
    client._thread.join(timeout=1.0)

    assert lost_reasons == ["Connection timed out"]
    assert fake_conn.pings
    assert not fake_conn.is_connected()
    assert fake_sock.closed is True
    assert fake_sock.shutdown_calls == 1
    assert not hasattr(fake_conn, "socket")


def test_on_disconnect_kills_connection_and_notifies_when_unexpected():
    lost_reasons = []
    app_stub = SimpleNamespace(
        notify=lambda *a, **k: None,
        handle_connection_lost=lost_reasons.append,
    )
    client = IRCApp(
        app=app_stub,
        server_list=[("irc.example.test", 6667)],
        nickname="tester",
        realname="Test User",
    )

    class FakeSocket:
        def __init__(self):
            self.closed = False

        def shutdown(self, how):
            pass

        def close(self):
            self.closed = True

    sock = FakeSocket()
    client.connection = SimpleNamespace(
        connected=True,
        socket=sock,
        is_connected=lambda: getattr(client.connection, "connected", False),
    )

    client.on_disconnect(
        client.connection, SimpleNamespace(arguments=["Connection reset by peer"])
    )

    assert lost_reasons == ["Connection reset by peer"]
    assert sock.closed is True
    assert client._running is False
    assert client._stopping is True


def test_connection_lost_ui_and_reconnect_button_preserve_existing_tabs(
    monkeypatch, tmp_path
):
    async def scenario():
        app = _prepare_test_app(monkeypatch, tmp_path)
        created_clients = []

        def fake_make_client(server, channels):
            client = SimpleNamespace(
                nickname=server.nickname,
                connection=SimpleNamespace(
                    is_connected=lambda: True,
                    privmsg=lambda target, msg: None,
                ),
                start_event_loop=lambda: None,
                stop=lambda: None,
            )
            created_clients.append((client, channels))
            return client

        app._make_irc_client = fake_make_client

        async with app.run_test(size=(100, 28)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()

            await app.connect_saved_server(1)
            await pilot.pause()

            screen = app.get_screen("irc", IRCScreen)
            tabbed = screen.query_one(TabbedContent)
            chat_input = screen.query_one("#chat-input", ChatInput)
            reconnect_btn = screen.query_one("#reconnect-button", Button)

            tabbed.active = "alpha"
            await pilot.pause()
            app.irc_message("12:00", "#alpha", "alice", "before disconnect", None)
            app.irc_message("12:00", "#beta", "bob", "unread beta msg", None)
            await app.received_private_message("12:00", "carol", "old pm", None)
            await pilot.pause()

            assert reconnect_btn.has_class("visible") is False

            # Simulate unexpected connection drop.
            app.handle_connection_lost("Connection reset by peer")
            await pilot.pause()

            assert app.connection_lost is True
            assert tabbed.get_tab("alpha").label_text == "(#alpha)"
            assert tabbed.get_tab("beta").label_text == "(#beta) (1)"
            assert tabbed.get_tab("carol").label_text == "(carol) (1)(*1)"
            assert chat_input.has_class("disconnected")
            assert chat_input.border_title == "Disconnected"
            assert "Disconnected" in chat_input.placeholder
            assert reconnect_btn.has_class("visible")
            assert reconnect_btn.disabled is False

            # Draft typed while disconnected should not be lost on Enter.
            chat_input.value = "unsent draft"
            await chat_input.action_submit()
            await pilot.pause()
            assert chat_input.value == "unsent draft"

            # Click Reconnect button and simulate IRC 001 + ZNC backlog replay.
            await pilot.click("#reconnect-button")
            await pilot.pause()
            assert len(created_clients) == 2
            assert reconnect_btn.disabled is True
            assert str(reconnect_btn.label) == "Reconnecting…"

            # Existing tabs and text were NOT cleared.
            alpha_lines_before = [
                str(w.content) for w in tabbed.get_pane("alpha").query(ChatMessage)
            ]
            assert any("before disconnect" in line for line in alpha_lines_before)

            # Simulate welcome + backlog arriving after reconnect.
            app.handle_connection_restored()
            app.irc_message("12:05", "#alpha", "alice", "backlog after reconnect", None)
            await pilot.pause()

            assert app.connection_lost is False
            assert tabbed.get_tab("alpha").label_text == "#alpha"
            assert tabbed.get_tab("beta").label_text == "#beta (1)"
            assert tabbed.get_tab("carol").label_text == "carol (1)(*1)"
            assert not chat_input.has_class("disconnected")
            assert chat_input.border_title is None
            assert chat_input.placeholder == ""
            assert reconnect_btn.has_class("visible") is False

            alpha_lines_after = [
                str(w.content) for w in tabbed.get_pane("alpha").query(ChatMessage)
            ]
            assert any("before disconnect" in line for line in alpha_lines_after)
            assert any("backlog after reconnect" in line for line in alpha_lines_after)
            carol_lines = [
                str(w.content) for w in tabbed.get_pane("carol").query(ChatMessage)
            ]
            assert any("old pm" in line for line in carol_lines)

    asyncio.run(scenario())

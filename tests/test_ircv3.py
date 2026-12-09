import asyncio
import base64
from datetime import datetime
from datetime import timezone
from types import SimpleNamespace

import textchat.ircchat as ircchat_module
from textchat.client import IRCApp
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.widgets.chatmessage import ChatMessage
from textchat.widgets.usertree import UserTree
from textual.widgets import TabbedContent


class RecordingConnection:
    def __init__(self):
        self.sent = []
        self.connected = False
        self.handlers = {}
        self.buffer_class = lambda: SimpleNamespace()

    def encode(self, value):
        return value.encode("utf-8")

    def cap(self, subcommand, *args):
        self.sent.append(("CAP", subcommand, *args))

    def pass_(self, password):
        self.sent.append(("PASS", password))

    def nick(self, nickname):
        self.sent.append(("NICK", nickname))

    def user(self, username, ircname):
        self.sent.append(("USER", username, ircname))

    def send_items(self, *items):
        self.sent.append(tuple(items))

    def privmsg(self, target, message):
        self.sent.append(("PRIVMSG", target, message))

    def action(self, target, action):
        self.sent.append(("ACTION", target, action))

    def _handle_event(self, event):
        self.sent.append(("EVENT", event.type, event.arguments))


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
    return TextChat()


def test_cap_ls_302_multiline_negotiates_znc_capabilities_before_end():
    app_stub = SimpleNamespace(notify=lambda *a, **k: None)
    client = IRCApp(
        app=app_stub,
        server_list=[("znc.example.test", 6697)],
        nickname="tester",
        realname="Test User",
        ident_password="znc-pass",
        znc_username="alice",
        znc_network="libera",
    )
    conn = RecordingConnection()
    client.connection = conn
    client.reactor._on_connect = lambda sock: None

    client.connect(
        "znc.example.test",
        6697,
        "tester",
        password="znc-pass",
        username="alice/libera",
        ircname="tester",
        connect_factory=lambda addr: SimpleNamespace(),
    )

    assert conn.sent == [
        ("CAP", "LS", "302"),
        ("PASS", "znc-pass"),
        ("NICK", "tester"),
        ("USER", "alice/libera", "tester"),
    ]
    conn.sent.clear()

    # Multi-line CAP 302 LS response.
    client.on_cap(
        conn,
        SimpleNamespace(
            arguments=["LS", "*", "extended-join multi-prefix server-time sasl=PLAIN"]
        ),
    )
    assert conn.sent == []

    client.on_cap(
        conn,
        SimpleNamespace(arguments=["LS", "echo-message away-notify account-notify"]),
    )
    assert conn.sent == [
        (
            "CAP",
            "REQ",
            "server-time",
            "multi-prefix",
            "echo-message",
            "away-notify",
            "account-notify",
        )
    ]
    conn.sent.clear()

    client.on_cap(
        conn,
        SimpleNamespace(
            arguments=["ACK", "server-time echo-message away-notify account-notify"]
        ),
    )
    assert client.enabled_caps == {
        "server-time",
        "echo-message",
        "away-notify",
        "account-notify",
    }
    assert client.supports_echo_message is True
    assert conn.sent == [("CAP", "END")]


def test_cap_negotiation_supports_sasl_and_znc_server_time_iso_fallback():
    app_stub = SimpleNamespace(notify=lambda *a, **k: None)
    client = IRCApp(
        app=app_stub,
        server_list=[("znc.example.test", 6697)],
        nickname="tester",
        realname="Test User",
        ident_password="secret",
        sasl_login="alice/libera",
    )
    conn = RecordingConnection()
    client.connection = conn
    client.reactor._on_connect = lambda sock: None

    client.connect(
        "znc.example.test",
        6697,
        "tester",
        password="secret",
        username="alice/libera",
        ircname="tester",
        connect_factory=lambda addr: SimpleNamespace(),
        sasl_login="alice/libera",
    )
    conn.sent.clear()

    client.on_cap(
        conn,
        SimpleNamespace(arguments=["LS", "sasl znc.in/server-time-iso"]),
    )
    assert conn.sent == [("CAP", "REQ", "sasl", "znc.in/server-time-iso")]
    conn.sent.clear()

    client.on_cap(
        conn,
        SimpleNamespace(arguments=["ACK", "sasl znc.in/server-time-iso"]),
    )
    assert conn.sent == [("AUTHENTICATE", "PLAIN")]
    conn.sent.clear()

    client.on_authenticate(conn, SimpleNamespace(target="+"))
    expected = base64.b64encode(b"\x00alice/libera\x00secret").decode()
    assert conn.sent == [("AUTHENTICATE", expected)]
    conn.sent.clear()

    client.on_saslsuccess(conn, SimpleNamespace(arguments=[]))
    assert conn.sent == [("CAP", "END")]


def test_server_time_tags_stamp_znc_playback_messages():
    captured_channel = []
    captured_pm = []
    captured_actions = []
    app_stub = SimpleNamespace(
        handle_irc_message=lambda *a, **kw: captured_channel.append((a, kw)),
        handle_private_message=lambda *a, **kw: captured_pm.append((a, kw)),
        handle_irc_action=lambda *a, **kw: captured_actions.append((a, kw)),
        handle_private_action=lambda *a, **kw: captured_actions.append((a, kw)),
        ensure_channel_tab=lambda ch: None,
        update_channel_tree=lambda ch, users: None,
    )
    client = IRCApp(
        app=app_stub,
        server_list=[("znc.example.test", 6697)],
        nickname="tester",
        realname="Test User",
    )

    utc_dt = datetime(2026, 12, 6, 14, 5, 30, tzinfo=timezone.utc)
    local_dt = utc_dt.astimezone()
    expected_time = f"{local_dt.hour}:{local_dt.minute:02d}"
    tags = [{"key": "time", "value": "2026-12-06T14:05:30.123Z"}]

    client.on_pubmsg(
        None,
        SimpleNamespace(
            source=SimpleNamespace(nick="alice"),
            target="#python",
            arguments=["from znc buffer"],
            tags=tags,
        ),
    )
    client.on_privmsg(
        None,
        SimpleNamespace(
            source=SimpleNamespace(nick="bob"),
            target="tester",
            arguments=["pm from buffer"],
            tags=tags,
        ),
    )
    client.on_action(
        None,
        SimpleNamespace(
            source=SimpleNamespace(nick="carol"),
            target="#python",
            arguments=["waves"],
            tags=tags,
        ),
    )

    assert captured_channel[0][0][0] == expected_time
    assert captured_pm[0][0][0] == expected_time
    assert captured_actions[0][0][0] == expected_time


def test_echo_message_avoids_duplicates_and_routes_echoed_pm(monkeypatch, tmp_path):
    async def scenario():
        app = _prepare_test_app(monkeypatch, tmp_path)
        conn = RecordingConnection()
        conn.connected = True
        client = IRCApp(
            app=app,
            server_list=[("znc.example.test", 6697)],
            nickname="me",
            realname="me",
        )
        client.connection = conn
        client.enabled_caps = {"server-time", "echo-message"}
        app.irc_client = client

        async with app.run_test(size=(100, 26)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            # Pre-populate so we can verify live echo autoscroll vs old playback.
            for i in range(35):
                app.irc_message("12:00", "#alpha", "alice", f"old {i}", None)
            await pilot.pause()
            tabbed.scroll_to(y=5, animate=False, force=True)
            await pilot.pause()

            # Historical ZNC playback of our own old message must NOT autoscroll.
            old_tags = [{"key": "time", "value": "2025-01-01T10:00:00Z"}]
            client.on_pubmsg(
                conn,
                SimpleNamespace(
                    source=SimpleNamespace(nick="me"),
                    target="#alpha",
                    arguments=["old self playback"],
                    tags=old_tags,
                ),
            )
            await pilot.pause()
            assert tabbed.scroll_y == 5

            # Sending a new message with echo-message does not append locally first.
            await app._send_plain_message("hello me")
            await pilot.pause()
            assert ("PRIVMSG", "#alpha", "hello me") in conn.sent
            alpha_lines = [
                str(w.content) for w in tabbed.get_pane("alpha").query(ChatMessage)
            ]
            assert not any("hello me" in line for line in alpha_lines)

            # Live server echo renders once and scrolls to bottom without highlighting.
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            client.on_pubmsg(
                conn,
                SimpleNamespace(
                    source=SimpleNamespace(nick="me"),
                    target="#alpha",
                    arguments=["hello me"],
                    tags=[{"key": "time", "value": now_iso}],
                ),
            )
            await pilot.pause()
            alpha_widgets = list(tabbed.get_pane("alpha").query(ChatMessage))
            matching = [w for w in alpha_widgets if "hello me" in str(w.content)]
            assert len(matching) == 1
            assert not matching[0].has_class("highlight")
            assert tabbed.scroll_y == tabbed.max_scroll_y

            # Echoed outgoing PM goes to peer tab 'bob', not 'me'.
            await client._intercept_msg("/msg bob hi bob")
            await pilot.pause()
            client.on_privmsg(
                conn,
                SimpleNamespace(
                    source=SimpleNamespace(nick="me"),
                    target="bob",
                    arguments=["hi bob"],
                    tags=[{"key": "time", "value": now_iso}],
                ),
            )
            await pilot.pause()
            bob_lines = [
                str(w.content) for w in tabbed.get_pane("bob").query(ChatMessage)
            ]
            assert len(bob_lines) == 1
            assert "<me> hi bob" in bob_lines[0]

    asyncio.run(scenario())


def test_away_notify_and_account_notify_update_sidebar_and_pm_tab(
    monkeypatch, tmp_path
):
    async def scenario():
        app = _prepare_test_app(monkeypatch, tmp_path)
        client = IRCApp(
            app=app,
            server_list=[("znc.example.test", 6697)],
            nickname="me",
            realname="me",
        )
        app.irc_client = client

        async with app.run_test(size=(100, 26)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")
            app.add_to_tree("#alpha", {"@alice", "bob"})
            app.select_sidebar_channel("#alpha", activate_tab=True)
            await app.received_private_message("12:00", "alice", "hey", None)
            await pilot.pause()

            tags = [{"key": "time", "value": "2026-12-06T12:05:00Z"}]
            client.on_away(
                None,
                SimpleNamespace(
                    source=SimpleNamespace(nick="alice"),
                    arguments=["lunch"],
                    tags=tags,
                ),
            )
            client.on_account(
                None,
                SimpleNamespace(
                    source=SimpleNamespace(nick="alice"),
                    target="alice_acct",
                    arguments=[],
                    tags=tags,
                ),
            )
            await pilot.pause()

            user_tree = app.get_screen("irc", IRCScreen).query_one(UserTree)
            labels = [str(node.label) for node in user_tree.root.children]
            assert "@alice (away)" in labels
            assert "bob" in labels
            assert client.user_accounts["alice"] == "alice_acct"
            assert app.user_accounts["alice"] == "alice_acct"

            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            pm_lines = [
                str(w.content) for w in tabbed.get_pane("alice").query(ChatMessage)
            ]
            assert any("alice is away (lunch)" in line for line in pm_lines)
            assert any("alice identified as alice_acct" in line for line in pm_lines)

            # Returning from away and logging out of account updates both cleanly.
            client.on_away(
                None,
                SimpleNamespace(
                    source=SimpleNamespace(nick="alice"),
                    arguments=[],
                    tags=tags,
                ),
            )
            client.on_account(
                None,
                SimpleNamespace(
                    source=SimpleNamespace(nick="alice"),
                    target="*",
                    arguments=[],
                    tags=tags,
                ),
            )
            await pilot.pause()

            labels_after = [str(node.label) for node in user_tree.root.children]
            assert "@alice" in labels_after
            assert "alice" not in client.away_users
            assert "alice" not in client.user_accounts

    asyncio.run(scenario())

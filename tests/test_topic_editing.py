import asyncio
from types import SimpleNamespace

import textchat.ircchat as ircchat_module
from irc.client import NickMask
from textchat.client import IRCApp
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.screens.topic import TopicScreen
from textual.widgets import Button
from textual.widgets import Input
from textual.widgets import TabbedContent


class FakeConnection:
    def __init__(self, nickname="alice"):
        self.nickname = nickname
        self.topics = []
        self.items = []

    def get_nickname(self):
        return self.nickname

    def topic(self, channel, new_topic=None):
        self.topics.append((channel, new_topic))

    def send_items(self, *items):
        self.items.append(items)


def _prepare_test_app(monkeypatch, *, nickname="alice"):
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


def test_topic_privilege_tracks_plus_o_and_plus_upper_o():
    app = SimpleNamespace(
        update_channel_tree=lambda *a, **kw: None,
        handle_irc_message=lambda *a, **kw: None,
        ensure_channel_tab=lambda *a, **kw: None,
    )
    client = IRCApp(
        app=app,
        server_list=[("irc.example.test", 6667)],
        nickname="alice",
        realname="Alice",
    )

    client.on_namreply(
        None,
        SimpleNamespace(arguments=["=", "#ops", "@alice +bob %carol"]),
    )
    client.on_namreply(
        None,
        SimpleNamespace(arguments=["=", "#founders", "!alice ~erin &frank dave"]),
    )
    client.on_namreply(
        None,
        SimpleNamespace(arguments=["=", "#hostnames", "@alice!alice@host.net bob"]),
    )
    client.on_namreply(
        None,
        SimpleNamespace(arguments=["=", "#plain", "+alice %alice @bob"]),
    )

    assert client.has_topic_privilege("#ops") is True
    assert client.has_topic_privilege("#founders") is True
    assert client.has_topic_privilege("#hostnames") is True
    assert client.has_topic_privilege("#plain") is False

    # Self-JOIN replay should not shadow an existing prefixed roster entry, and
    # on_nick should keep privileges active immediately for the new nick.
    client.on_join(
        None,
        SimpleNamespace(
            source=NickMask("alice!alice@host.net"),
            target="#ops",
            arguments=[],
            tags=[],
        ),
    )
    assert "@alice" in client.channel_users["#ops"]
    assert "alice" not in client.channel_users["#ops"]

    client.on_nick(
        None,
        SimpleNamespace(
            source=NickMask("alice!alice@host.net"),
            target="alice2",
            arguments=[],
            tags=[],
        ),
    )
    assert client.nickname == "alice2"
    assert client.has_topic_privilege("#ops") is True
    client.nickname = "alice"
    client.channel_users["#ops"] = {"@alice", "+bob", "%carol"}
    client.channel_users["#founders"] = {"!alice", "~erin", "&frank", "dave"}

    # Dynamic MODE +O / -O and +o / -o transitions.
    client.on_mode(
        None,
        SimpleNamespace(
            target="#plain",
            source=NickMask("ChanServ!services@net"),
            arguments=["+O", "alice"],
            tags=[],
        ),
    )
    assert client.has_topic_privilege("#plain") is True

    client.on_mode(
        None,
        SimpleNamespace(
            target="#plain",
            source=NickMask("ChanServ!services@net"),
            arguments=["-O", "alice"],
            tags=[],
        ),
    )
    assert client.has_topic_privilege("#plain") is False

    client.on_mode(
        None,
        SimpleNamespace(
            target="#ops",
            source=NickMask("ChanServ!services@net"),
            arguments=["-o", "alice"],
            tags=[],
        ),
    )
    assert client.has_topic_privilege("#ops") is False


def test_edit_topic_button_guards_channels_and_submits_topic_modal(monkeypatch):
    app, client = _prepare_test_app(monkeypatch, nickname="alice")
    warnings = []
    monkeypatch.setattr(
        app, "notify", lambda msg, **kw: warnings.append((msg, kw.get("severity")))
    )

    async def scenario():
        async with app.run_test(size=(100, 32)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_server_status_tab()
            await app._ensure_channel_tab("#opchan")
            await app._ensure_channel_tab("#normal")

            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            edit_btn = app.get_screen("irc", IRCScreen).query_one(
                "#edit-topic-button", Button
            )

            # Seed roster & cached topic.
            client.on_namreply(
                None,
                SimpleNamespace(arguments=["=", "#opchan", "@alice bob"]),
            )
            client.on_endofnames(None, SimpleNamespace(arguments=["#opchan"]))
            client.on_namreply(
                None,
                SimpleNamespace(arguments=["=", "#normal", "+alice @bob"]),
            )
            client.on_endofnames(None, SimpleNamespace(arguments=["#normal"]))
            app.update_channel_topic("#opchan", "Initial topic")
            app.update_channel_topic("#normal", "Locked topic")
            await pilot.pause()

            # Status tab hides the Edit topic button.
            tabbed.active = app.SERVER_STATUS_TAB_ID
            await pilot.pause()
            assert edit_btn.disabled is True
            assert edit_btn.has_class("visible") is False

            # Regular/voiced tab (#normal) hides the button and blocks /topic <text>.
            tabbed.active = "normal"
            await pilot.pause()
            assert edit_btn.disabled is True
            assert edit_btn.has_class("visible") is False

            await app._handle_chat_command("/topic")
            assert client.connection.topics == [("#normal", None)]

            await app._handle_chat_command("/topic Attempted hijack")
            assert client.connection.topics == [("#normal", None)]
            assert warnings[-1][1] == "warning"
            assert "+o or +O" in warnings[-1][0]

            # Grant +O dynamically on #normal -> button appears and enables!
            client.on_mode(
                None,
                SimpleNamespace(
                    target="#normal",
                    source=NickMask("Oper!oper@net"),
                    arguments=["+O", "alice"],
                    tags=[],
                ),
            )
            await pilot.pause()
            assert edit_btn.disabled is False
            assert edit_btn.has_class("visible") is True

            # Switch to #opchan (+o), button is visible; open modal via button.
            tabbed.active = "opchan"
            await pilot.pause()
            assert edit_btn.disabled is False
            assert edit_btn.has_class("visible") is True

            await pilot.click("#edit-topic-button")
            await pilot.pause()
            assert isinstance(app.screen, TopicScreen)
            topic_input = app.screen.query_one("#topic-input", Input)
            assert topic_input.value == "Initial topic"

            await pilot.click("#cancel")
            await pilot.pause()
            assert not isinstance(app.screen, TopicScreen)
            assert client.connection.topics == [("#normal", None)]

            # Open modal again and save a new topic.
            await pilot.pause(edit_btn.active_effect_duration + 0.05)
            await pilot.click("#edit-topic-button")
            await pilot.pause()
            assert isinstance(app.screen, TopicScreen)
            app.screen.query_one("#topic-input", Input).value = "Updated topic"
            await pilot.click("#save")
            await pilot.pause()
            assert client.connection.topics[-1] == ("#opchan", "Updated topic")

            # Open modal and clear topic -> sends explicit ':' topic clear.
            await pilot.pause(edit_btn.active_effect_duration + 0.05)
            await pilot.click("#edit-topic-button")
            await pilot.pause()
            await pilot.click("#clear")
            await pilot.pause()
            assert client.connection.items[-1] == ("TOPIC", "#opchan", ":")

    asyncio.run(scenario())

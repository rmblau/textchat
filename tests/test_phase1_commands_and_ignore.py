import asyncio
from types import SimpleNamespace

import textchat.client as client_module
import textchat.db.base as db_base
import textchat.db.db as db_module
import textchat.ircchat as ircchat_module
from irc.client import NickMask
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from textchat.client import IRCApp
from textchat.db.db import ChannelOperations
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.screens.whois import WhoisScreen
from textchat.utils.irc_message import format_ban_mask
from textchat.utils.irc_message import match_ignore_mask
from textchat.widgets.chatmessage import ChatMessage
from textual.widgets import TabbedContent


class FakeConnection:
    def __init__(self, nickname="alice"):
        self.nickname = nickname
        self.modes = []
        self.items = []
        self.privmsgs = []
        self.ctcp_replies = []
        self.names_calls = []
        self.whowas_calls = []
        self.raw_lines = []
        self.joined = []
        self.kicks = []

    def is_connected(self):
        return True

    def mode(self, target, command):
        self.modes.append((target, command))

    def send_items(self, *items):
        self.items.append(items)

    def privmsg(self, target, text):
        self.privmsgs.append((target, text))

    def ctcp_reply(self, target, parameter):
        self.ctcp_replies.append((target, parameter))

    def names(self, channels=None):
        self.names_calls.append(channels)

    def whowas(self, nick, max="", server=""):
        self.whowas_calls.append(nick)

    def send_raw(self, line):
        self.raw_lines.append(line)

    def join(self, channel, key=""):
        self.joined.append((channel, key))

    def kick(self, channel, nick, reason=""):
        self.kicks.append((channel, nick, reason))


def _prepare_app(monkeypatch, *, nickname="alice"):
    async def noop_async(*args, **kwargs):
        return None

    async def fake_spellcheck(self):
        return {"enabled": False, "delay_ms": 250, "suggestion_limit": 5}

    async def fake_logging(self):
        return {"enabled": False, "directory": "/tmp/textchat-test-logs"}

    async def fake_color(self):
        return "green"

    async def fake_servers(self):
        return [SimpleNamespace(id=1)]

    monkeypatch.setattr(ircchat_module, "create_table", noop_async)
    monkeypatch.setattr(
        TextChat, "request_macos_notification_permission", lambda self: None
    )
    monkeypatch.setattr(TextChat, "show_network_picker", noop_async)
    monkeypatch.setattr(
        ircchat_module.ChannelOperations, "get_spellcheck_settings", fake_spellcheck
    )
    monkeypatch.setattr(
        ircchat_module.ChannelOperations, "get_logging_settings", fake_logging
    )
    monkeypatch.setattr(
        ircchat_module.ChannelOperations, "get_sidebar_color", fake_color
    )
    monkeypatch.setattr(ircchat_module.ChannelOperations, "get_servers", fake_servers)
    monkeypatch.setattr(
        client_module.ChannelOperations, "add_channel_to_list", noop_async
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


def test_mask_helpers():
    assert format_ban_mask("@alice") == "alice!*@*"
    assert format_ban_mask("*!*@bad.host") == "*!*@bad.host"
    assert match_ignore_mask("spammer", "Spammer")
    assert match_ignore_mask("troll*", "troll42")
    assert match_ignore_mask("*!*@bad.host", "bob", "ident", "bad.host")
    assert not match_ignore_mask("*!*@bad.host", "bob", "ident", "good.host")


def test_mode_ban_banlist_names_query_ctcp_whowas_and_raw(monkeypatch):
    app, client = _prepare_app(monkeypatch)
    shown_whois = []
    monkeypatch.setattr(
        app, "handle_whois_result", lambda info: shown_whois.append(info)
    )

    async def scenario():
        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_server_status_tab()
            await app._ensure_channel_tab("#alpha")
            client.channel_names["#alpha"] = "#alpha"
            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            tabbed.active = "alpha"
            await pilot.pause()

            await app._handle_chat_command("/mode")
            await app._handle_chat_command("/mode +m")
            await app._handle_chat_command("/mode #alpha +o @bob")
            await app._handle_chat_command("/ban bob")
            await app._handle_chat_command("/unban *!*@bad.host")
            await app._handle_chat_command("/banlist")
            await app._handle_chat_command("/names")
            await app._handle_chat_command("/names #beta")
            await app._handle_chat_command("/query @carol Hey there")
            await app._handle_chat_command("/whowas oldnick")
            await app._handle_chat_command("/ctcp bob PING 12345")
            await app._handle_chat_command("/raw CAP REQ :extended-join")
            await app._handle_chat_command("/quote PING :check")
            await pilot.pause()

            assert ("MODE", "#alpha") in client.connection.items
            assert ("#alpha", "+m") in client.connection.modes
            assert ("#alpha", "+o @bob") in client.connection.modes
            assert ("#alpha", "+b bob!*@*") in client.connection.modes
            assert ("#alpha", "-b *!*@bad.host") in client.connection.modes
            assert ("#alpha", "b") in client.connection.modes
            assert client.connection.names_calls == [["#alpha"], ["#beta"]]
            assert ("carol", "Hey there") in client.connection.privmsgs
            assert ("bob", "\x01PING 12345\x01") in client.connection.privmsgs
            assert client.connection.whowas_calls == ["oldnick"]
            assert client.connection.raw_lines == [
                "CAP REQ :extended-join",
                "PING :check",
            ]

            # Channel modes / banlist replies route to the channel.
            client.on_channelmodeis(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["#alpha", "+nt"],
                    tags=[],
                ),
            )
            client.on_banlist(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["#alpha", "*!*@bad.host", "alice"],
                    tags=[],
                ),
            )
            client.on_endofbanlist(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["#alpha", "End of channel ban list"],
                    tags=[],
                ),
            )

            # CTCP auto-replies and ACTION deduplication.
            client.on_ctcp(
                None,
                SimpleNamespace(
                    source=NickMask("bob!u@h"),
                    arguments=["ACTION", "waves"],
                    tags=[],
                ),
            )
            client.on_ctcp(
                None,
                SimpleNamespace(
                    source=NickMask("bob!u@h"),
                    arguments=["VERSION"],
                    tags=[],
                ),
            )
            client.on_ctcp(
                None,
                SimpleNamespace(
                    source=NickMask("bob!u@h"),
                    arguments=["PING", "999"],
                    tags=[],
                ),
            )
            client.on_ctcpreply(
                None,
                SimpleNamespace(
                    source=NickMask("bob!u@h"),
                    arguments=["VERSION", "MyClient 1.0"],
                    tags=[],
                ),
            )

            # WHOWAS populates WhoisInfo.
            client.on_whowasuser(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["oldnick", "~old", "old.host", "*", "Old User"],
                    tags=[],
                ),
            )
            client.on_endofwhowas(
                None,
                SimpleNamespace(
                    source=NickMask("irc.example.test"),
                    arguments=["oldnick", "End of WHOWAS"],
                    tags=[],
                ),
            )
            await pilot.pause()

            assert (
                "bob",
                "VERSION TextChat IRC client",
            ) in client.connection.ctcp_replies
            assert ("bob", "PING 999") in client.connection.ctcp_replies
            assert all(arg[1] != "ACTION" for arg in client.connection.ctcp_replies)
            assert len(shown_whois) == 1
            assert shown_whois[0].nickname == "oldnick"
            assert shown_whois[0].username == "~old"
            assert shown_whois[0].hostname == "old.host"

            alpha_text = "\n".join(
                str(msg.render()) for msg in tabbed.get_pane("alpha").query(ChatMessage)
            )
            assert "modes +nt" in alpha_text
            assert "ban: *!*@bad.host (set by alice)" in alpha_text

            status_text = "\n".join(
                str(msg.render())
                for msg in tabbed.get_pane(app.SERVER_STATUS_TAB_ID).query(ChatMessage)
            )
            assert "CTCP VERSION reply: MyClient 1.0" in status_text

            assert tabbed.get_pane("carol") is not None
            assert isinstance(app.screen, IRCScreen) or isinstance(
                app.screen, WhoisScreen
            )

    asyncio.run(scenario())


def test_ignore_persistence_and_incoming_filtering(monkeypatch, tmp_path):
    db_path = tmp_path / "ignore.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    monkeypatch.setattr(db_base, "engine", engine)
    monkeypatch.setattr(db_base, "Session", session_factory)
    monkeypatch.setattr(db_module, "Session", session_factory)

    app, client = _prepare_app(monkeypatch)
    invites = []
    monkeypatch.setattr(
        app,
        "handle_incoming_invite",
        lambda ch, inv: invites.append((ch, inv)),
    )

    async def scenario():
        await db_base.create_table()
        monkeypatch.setattr(ircchat_module, "create_table", lambda: asyncio.sleep(0))

        async with app.run_test() as pilot:
            await app.push_screen("irc")
            await pilot.pause()
            await app._ensure_channel_tab("#alpha")

            await app._handle_chat_command("/ignore troll*")
            await app._handle_chat_command("/ignore *!*@bad.host")
            await pilot.pause()

            assert app.ignore_masks == ["troll*", "*!*@bad.host"]
            saved = await ChannelOperations().get_ignore_list()
            assert saved == ["troll*", "*!*@bad.host"]

            # Ignored user events are dropped.
            client.on_pubmsg(
                None,
                SimpleNamespace(
                    source=NickMask("troll99!u@good.host"),
                    target="#alpha",
                    arguments=["spam message"],
                    tags=[],
                ),
            )
            client.on_privmsg(
                None,
                SimpleNamespace(
                    source=NickMask("someone!u@bad.host"),
                    target="alice",
                    arguments=["secret spam"],
                    tags=[],
                ),
            )
            client.on_action(
                None,
                SimpleNamespace(
                    source=NickMask("troll99!u@good.host"),
                    target="#alpha",
                    arguments=["dances"],
                    tags=[],
                ),
            )
            client.on_pubnotice(
                None,
                SimpleNamespace(
                    source=NickMask("someone!u@bad.host"),
                    target="#alpha",
                    arguments=["ignored notice"],
                    tags=[],
                ),
            )
            client.on_invite(
                None,
                SimpleNamespace(
                    source=NickMask("troll99!u@good.host"),
                    arguments=["#spamchan"],
                    tags=[],
                ),
            )

            # Allowed user message still renders.
            client.on_pubmsg(
                None,
                SimpleNamespace(
                    source=NickMask("bob!u@good.host"),
                    target="#alpha",
                    arguments=["hello friend"],
                    tags=[],
                ),
            )
            await pilot.pause()

            tabbed = app.get_screen("irc", IRCScreen).query_one(TabbedContent)
            alpha_text = "\n".join(
                str(msg.render()) for msg in tabbed.get_pane("alpha").query(ChatMessage)
            )
            assert "spam message" not in alpha_text
            assert "dances" not in alpha_text
            assert "ignored notice" not in alpha_text
            assert "hello friend" in alpha_text
            assert invites == []

            await app._handle_chat_command("/unignore troll*")
            assert app.ignore_masks == ["*!*@bad.host"]
            assert await ChannelOperations().get_ignore_list() == ["*!*@bad.host"]

        await engine.dispose()

    asyncio.run(scenario())

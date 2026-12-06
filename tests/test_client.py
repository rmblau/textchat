import asyncio
from types import SimpleNamespace

from textchat.client import IRCApp


class FakeConnection:
    def __init__(self):
        self.messages = []

    def privmsg(self, target, message):
        self.messages.append((target, message))


def make_client():
    app = SimpleNamespace(
        notifications=[],
        private_messages=[],
        received_private_messages=[],
        channel_updates=[],
        channel_messages=[],
    )
    app.notify = app.notifications.append

    async def display_sent_private_message(nickname, message):
        app.private_messages.append((nickname, message))

    app.display_sent_private_message = display_sent_private_message

    def handle_private_message(time, sender, message, classes):
        app.received_private_messages.append((time, sender, message, classes))

    app.handle_private_message = handle_private_message

    def update_channel_tree(channel, users):
        app.channel_updates.append((channel, users))

    def handle_irc_message(*args, **kwargs):
        app.channel_messages.append((args, kwargs))

    app.update_channel_tree = update_channel_tree
    app.handle_irc_message = handle_irc_message
    client = IRCApp(
        app=app,
        server_list=[("irc.example.test", 6667)],
        nickname="tester",
        realname="Test User",
    )
    client.connection = FakeConnection()
    return client, app


def test_msg_sends_private_message_to_nickname():
    client, app = make_client()

    handled = asyncio.run(client._intercept_msg("/msg @alice hello there"))

    assert handled is True
    assert client.connection.messages == [("alice", "hello there")]
    assert app.private_messages == [("alice", "hello there")]
    assert app.notifications == []


def test_msg_without_nickname_or_message_shows_usage():
    client, app = make_client()

    handled = asyncio.run(client._intercept_msg("/msg alice"))

    assert handled is True
    assert client.connection.messages == []
    assert app.private_messages == []
    assert app.notifications == ["Usage: /msg <nickname> <message>"]


def test_private_notices_are_routed_as_private_messages():
    client, app = make_client()
    event = SimpleNamespace(
        source=SimpleNamespace(nick="NickServ"),
        arguments=["Information about alice"],
    )

    client.on_privnotice(None, event)

    _, sender, message, classes = app.received_private_messages[0]
    assert (sender, message, classes) == ("NickServ", "Information about alice", None)


def test_mode_changes_are_logged_and_update_user_prefixes():
    client, app = make_client()
    client.channel_names["#python"] = "#python"
    client.channel_users["#python"] = {"alice", "+bob", "@+carol"}
    event = SimpleNamespace(
        target="#python",
        source=SimpleNamespace(nick="ChanServ"),
        arguments=["+o-v", "alice", "bob"],
    )

    client.on_mode(None, event)

    assert client.channel_users["#python"] == {"@alice", "bob", "@+carol"}
    assert app.channel_updates == [("#python", {"@alice", "bob", "@+carol"})]
    args, kwargs = app.channel_messages[0]
    assert args[1:4] == ("#python", "ChanServ", "sets mode +o-v alice bob")
    assert kwargs == {"mark_unread": False}


def test_mode_with_channel_parameters_keeps_later_status_targets_aligned():
    client, _ = make_client()
    client.channel_users["#python"] = {"alice"}
    event = SimpleNamespace(
        target="#python",
        source=SimpleNamespace(nick="Oper"),
        arguments=["+klv", "secret", "100", "alice"],
    )

    client.on_mode(None, event)

    assert client.channel_users["#python"] == {"+alice"}

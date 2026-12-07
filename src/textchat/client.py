import functools
import ssl
import threading
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime

import irc
from irc.client import SimpleIRCClient

from .db.db import ChannelOperations


@dataclass
class WhoisInfo:
    """Information returned by one IRC WHOIS response."""

    nickname: str
    username: str | None = None
    hostname: str | None = None
    realname: str | None = None
    server: str | None = None
    server_info: str | None = None
    account: str | None = None
    channels: list[str] = field(default_factory=list)
    idle_seconds: int | None = None
    error: str | None = None


class IRCApp(SimpleIRCClient):
    _STATUS_PREFIXES = {
        "q": "~",
        "a": "&",
        "o": "@",
        "h": "%",
        "v": "+",
    }
    _STATUS_PREFIX_ORDER = "~&@%+"
    _MODES_WITH_ARGUMENT = frozenset("beIqahov")
    _MODES_WITH_ARGUMENT_WHEN_SET = frozenset("kl")

    def __init__(
        self,
        app,
        server_list,
        nickname,
        realname,
        ident_password=None,
        znc_username=None,
        znc_network=None,
        use_tls=False,
        channels=None,
        sasl_login=None,
    ):
        super().__init__()

        self.app = app
        self.server_list = server_list
        self.server_name = server_list[0][0]
        self.server_port = int(server_list[0][1])

        self.nickname = nickname
        self.realname = realname
        self.ident_password = ident_password

        # Optional ZNC connection settings.
        self.znc_username = znc_username
        self.znc_network = znc_network
        self.use_tls = use_tls

        self.channels = channels if channels is not None else []
        self.sasl_login = sasl_login

        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._welcome_timer: threading.Timer | None = None
        self._running = False
        self._stopping = False
        self.channel_users = {}
        self.channel_names = {}
        self._names_in_progress = set()
        self._whois_requests = {}

    @staticmethod
    def _channel_key(channel):
        return channel.casefold()

    @staticmethod
    def _nickname_key(nickname):
        return nickname.lstrip("@+%&~").casefold()

    def _publish_channel_users(self, channel):
        """Refresh the UI with members belonging to just this channel."""
        channel_key = self._channel_key(channel)
        self.app.update_channel_tree(
            self.channel_names.get(channel_key, channel),
            self.channel_users.get(channel_key, set()).copy(),
        )

    def _remove_user_from_channel(self, channel, nickname):
        channel_key = self._channel_key(channel)
        users = self.channel_users.get(channel_key)
        if users is None:
            return

        nickname_key = self._nickname_key(nickname)
        self.channel_users[channel_key] = {
            user for user in users if self._nickname_key(user) != nickname_key
        }
        self._publish_channel_users(channel)

    def _update_user_status(self, channel, nickname, mode, adding):
        """Apply one channel privilege mode to the cached NAMES entry."""
        channel_key = self._channel_key(channel)
        users = self.channel_users.setdefault(channel_key, set())
        nickname_key = self._nickname_key(nickname)
        existing = next(
            (user for user in users if self._nickname_key(user) == nickname_key),
            None,
        )
        base_nickname = (
            existing.lstrip("@+%&~") if existing else nickname.lstrip("@+%&~")
        )
        prefixes = (
            set(existing[: len(existing) - len(existing.lstrip("@+%&~"))])
            if existing
            else set()
        )
        prefix = self._STATUS_PREFIXES[mode]
        if adding:
            prefixes.add(prefix)
        else:
            prefixes.discard(prefix)

        if existing is not None:
            users.remove(existing)
        ordered_prefixes = "".join(
            candidate
            for candidate in self._STATUS_PREFIX_ORDER
            if candidate in prefixes
        )
        users.add(ordered_prefixes + base_nickname)

    def _dispatcher(self, connection, event):
        if self._stopping:
            return
        super()._dispatcher(connection, event)

    def start_event_loop(self):
        if self._running:
            return

        self._running = True
        self._stopping = False
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._irc_event_loop,
            name="irc-reactor",
            daemon=True,
        )
        self._thread.start()

    def _disconnect_connection(self) -> None:
        """Send IRC QUIT and close the socket from the owning thread."""
        try:
            if self.connection.is_connected():
                self.connection.disconnect("Textchat exiting")
        except Exception:
            pass

    def _irc_event_loop(self):
        try:
            self.start()
        finally:
            self._running = False
            self._disconnect_connection()

    def stop(self):
        """Signal the IRC loop to quit, disconnect cleanly, and wait briefly."""
        if self._stopping:
            return

        self._stopping = True
        self._running = False
        self._stop_event.set()
        if self._welcome_timer is not None:
            self._welcome_timer.cancel()
            self._welcome_timer = None

        thread = self._thread
        if thread is not None and thread.is_alive():
            if threading.current_thread() is not thread:
                thread.join(timeout=1.5)
            return

        self._disconnect_connection()

    def start(self):
        # Normal IRC: username is the nickname.
        # ZNC: username becomes "znc-user/network".
        username = self.znc_username or self.nickname
        if self.znc_username and self.znc_network:
            username = f"{self.znc_username}/{self.znc_network}"

        options = {
            "server": self.server_name,
            "port": self.server_port,
            "nickname": self.nickname,
            "username": username,
            "ircname": self.realname,
            "password": self.ident_password,
        }

        # TLS is independent of SASL and port number.
        if self.use_tls:
            context = ssl.create_default_context()
            options["connect_factory"] = irc.connection.Factory(
                wrapper=functools.partial(
                    context.wrap_socket,
                    server_hostname=self.server_name,
                )
            )

        # Leave this false for ordinary ZNC PASS authentication.
        # When enabled, python-irc uses the password for SASL instead of PASS.
        if self.sasl_login:
            options["sasl_login"] = username

        self.connect(**options)
        while self._running and not self._stop_event.is_set():
            self.reactor.process_once(timeout=0.1)

    def _schedule_connected_notice(self) -> None:
        """Notify the UI shortly after welcome without blocking the reactor."""
        if self._welcome_timer is not None:
            self._welcome_timer.cancel()

        def notify_connected() -> None:
            if not self._stopping and self._running:
                self.app.notify("Connected!")

        timer = threading.Timer(7.0, notify_connected)
        timer.daemon = True
        self._welcome_timer = timer
        timer.start()

    def on_welcome(self, connection, event):
        candidates = (
            getattr(event, "target", None),
            connection.get_nickname(),
        )
        for candidate in candidates:
            if candidate and not any(char.isspace() for char in candidate):
                self.nickname = candidate
                break
        else:
            welcome = connection.get_nickname() or ""
            if welcome.startswith("Welcome to "):
                self.nickname = welcome.rsplit(maxsplit=1)[-1]

        for channel in self.channels:
            connection.join(channel)

        self._schedule_connected_notice()

    async def _intercept_kick(self, message):
        command, _, rest = message.partition(" ")
        if command != "/kick":
            return False

        parts = rest.split(maxsplit=2)
        if len(parts) < 2:
            self.app.notify("Usage: /kick <channel> <nickname> [reason]")
            return True

        channel, nickname = parts[:2]
        reason = parts[2] if len(parts) == 3 else ""
        self.connection.kick(channel, nickname.lstrip("@+%&~"), reason)
        return True

    async def _intercept_invite(self, message):
        command, _, rest = message.partition(" ")
        if command != "/invite":
            return False

        parts = rest.split()
        if len(parts) != 2:
            self.app.notify("Usage: /invite <nickname> <channel>")
            return True

        nickname, channel = parts
        nickname = nickname.lstrip("@+%&~")
        if not nickname or not channel or channel[0] not in "#&!+":
            self.app.notify("Usage: /invite <nickname> <channel>")
            return True

        self.connection.invite(nickname, channel)
        return True

    async def _intercept_nick(self, message):
        command, _, new_nick = message.partition(" ")
        if command != "/nick":
            return False

        if not new_nick.strip():
            self.app.notify("Usage: /nick <new_nickname>")
            return True

        self.connection.nick(new_nick.strip())
        return True

    async def join_channel(self, channel: str) -> bool:
        """Join *channel*, persist it to the active profile, and open its tab."""
        channel = channel.strip()
        if not channel:
            return False

        if any(existing.casefold() == channel.casefold() for existing in self.channels):
            self.app.notify(f"Already in {channel}!")
            return False

        self.connection.join(channel)
        self.channels.append(channel)

        channel_ops = ChannelOperations()
        await channel_ops.add_channel_to_list(
            channel,
            self.app.active_server_id,
        )
        await self.app._ensure_channel_tab(channel)
        return True

    async def _intercept_join(self, message):
        if message.startswith("/join"):
            parts = message.split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip():
                self.app.notify("Usage: /join <channel>")
                return True

            await self.join_channel(parts[1].split()[0])
            return True

        return False

    def request_whois(self, nickname):
        """Request WHOIS data and retain the response until it is complete."""
        nickname = nickname.lstrip("@+%&~")
        if not nickname:
            return

        self._whois_requests[nickname.casefold()] = WhoisInfo(nickname=nickname)
        self.connection.whois(nickname)

    def _whois_info(self, event):
        if not event.arguments:
            return None

        return self._whois_requests.get(event.arguments[0].casefold())

    def on_whoisuser(self, connection, event):
        # RPL_WHOISUSER: <nick> <username> <host> * :<real name>
        info = self._whois_info(event)
        if info is not None and len(event.arguments) >= 5:
            info.username = event.arguments[1]
            info.hostname = event.arguments[2]
            info.realname = event.arguments[4]

    def on_whoisserver(self, connection, event):
        # RPL_WHOISSERVER: <nick> <server> :<server description>
        info = self._whois_info(event)
        if info is not None and len(event.arguments) >= 3:
            info.server = event.arguments[1]
            info.server_info = event.arguments[2]

    def on_whoischannels(self, connection, event):
        info = self._whois_info(event)
        if info is not None and len(event.arguments) >= 2:
            info.channels = event.arguments[1].split()

    def on_whoisidle(self, connection, event):
        info = self._whois_info(event)
        if info is not None and len(event.arguments) >= 2:
            try:
                info.idle_seconds = int(event.arguments[1])
            except ValueError:
                pass

    def on_whoisaccount(self, connection, event):
        info = self._whois_info(event)
        if info is not None and len(event.arguments) >= 2:
            info.account = event.arguments[1]

    def on_nosuchnick(self, connection, event):
        info = self._whois_info(event)
        if info is None:
            if event.arguments:
                target = event.arguments[0]
                detail = (
                    event.arguments[-1]
                    if len(event.arguments) > 1
                    else "No such nick/channel"
                )
                self.app.notify(f"{target}: {detail}", severity="warning")
            return

        info.error = event.arguments[-1] if len(event.arguments) > 1 else "No such nick"
        self._whois_requests.pop(info.nickname.casefold(), None)
        self.app.handle_whois_result(info)

    def on_inviting(self, connection, event):
        """Confirm an outgoing channel invitation returned by RPL_INVITING."""
        if len(event.arguments) < 2:
            return

        nickname, channel = event.arguments[:2]
        self.app.handle_invite_sent(channel, nickname)

    def on_invite(self, connection, event):
        """Notify the UI when another user invites us to a channel."""
        if not event.arguments:
            return

        inviter = event.source.nick if event.source else "Server"
        channel = event.arguments[0]
        self.app.handle_incoming_invite(channel, inviter)

    def _notify_channel_error(self, event, default_message: str) -> None:
        if not event.arguments:
            self.app.notify(default_message, severity="warning")
            return

        detail = event.arguments[-1] if len(event.arguments) > 1 else default_message
        self.app.notify(f"{event.arguments[0]}: {detail}", severity="warning")

    def on_useronchannel(self, connection, event):
        """Notify when an /invite target is already in the channel."""
        self._notify_channel_error(event, "User is already on channel")

    def on_inviteonlychan(self, connection, event):
        """Notify when joining a channel requires an invitation."""
        self._notify_channel_error(event, "Cannot join channel (+i)")

    def on_chanoprivsneeded(self, connection, event):
        """Notify when a channel action requires operator privileges."""
        self._notify_channel_error(event, "You're not a channel operator")

    def on_endofwhois(self, connection, event):
        info = self._whois_info(event)
        if info is None:
            return

        self._whois_requests.pop(info.nickname.casefold(), None)
        self.app.handle_whois_result(info)

    async def _intercept_whois(self, message):
        command, _, nickname = message.partition(" ")
        if command != "/whois":
            return False

        if not nickname.strip():
            self.app.notify("Usage: /whois <nickname>")
            return True

        self.request_whois(nickname.strip())
        return True

    async def _intercept_msg(self, message):
        """Send a direct message from ``/msg <nickname> <message>``."""
        command, _, rest = message.partition(" ")
        if command != "/msg":
            return False

        nickname, separator, private_message = rest.strip().partition(" ")
        nickname = nickname.lstrip("@+%&~")
        private_message = private_message.lstrip()
        if not nickname or not separator or not private_message:
            self.app.notify("Usage: /msg <nickname> <message>")
            return True

        self.connection.privmsg(nickname, private_message)
        await self.app.display_sent_private_message(nickname, private_message)
        return True

    def send_private_message(self, target, message):
        self.connection.privmsg(target, message)

    async def _intercept_part(self, message):
        command, _, channel = message.partition(" ")
        if command != "/part":
            return False

        if not channel.strip():
            self.app.notify("Usage: /part <channel>")
            return True

        await self.part_channel(channel.strip().split(maxsplit=1)[0])
        return True

    async def part_channel(self, channel):
        """Part a channel whether it originated locally or through ZNC."""
        channel_key = self._channel_key(channel)
        self.connection.part(channel)
        if channel in self.channels:
            self.channels.remove(channel)

        # Do this before the server's PART reply arrives. Otherwise the reply
        # can publish the cached member list and recreate the removed node.
        self.channel_users.pop(channel_key, None)
        self.channel_names.pop(channel_key, None)
        self._names_in_progress.discard(channel_key)

        channel_ops = ChannelOperations()
        await channel_ops.delete_channel(channel, self.app.active_server_id)
        await self.app._close_channel_tab(channel)
        self.app.remove_from_tree(channel)

    def on_pubmsg(self, connection, event):
        sender = event.source.nick
        message = event.arguments[0]
        channel = event.target
        now = datetime.now()

        if now.minute <= 9:
            self.app.handle_irc_message(
                f"{now.hour}:0{now.minute}",
                channel,
                sender,
                message,
                classes=None,
            )
        else:
            self.app.handle_irc_message(
                f"{now.hour}:{now.minute}",
                channel,
                sender,
                message,
                classes=None,
            )

    def _handle_private_message(self, event):
        """Route a direct message or NOTICE to its private-message tab."""
        message = event.arguments[0]
        user = event.source.nick
        now = datetime.now()

        if now.minute <= 9:
            self.app.handle_private_message(
                f"{now.hour}:0{now.minute}",
                user,
                message,
                classes=None,
            )
        else:
            self.app.handle_private_message(
                f"{now.hour}:{now.minute}",
                user,
                message,
                classes=None,
            )

    def on_privmsg(self, connection, event):
        self._handle_private_message(event)

    def on_privnotice(self, connection, event):
        """Show service replies, which IRC servers commonly send as NOTICEs."""
        self._handle_private_message(event)

    def on_action(self, connection, event):
        """Display CTCP ACTION messages (the IRC representation of /me)."""
        sender = event.source.nick
        action = event.arguments[0]
        target = event.target
        now = datetime.now()
        timestamp = f"{now.hour}:{now.minute:02d}"

        if target and target[0] in "#&!+":
            self.app.handle_irc_action(
                timestamp,
                target,
                sender,
                action,
            )
        else:
            self.app.handle_private_action(
                timestamp,
                sender,
                action,
            )

    def on_mode(self, connection, event):
        """Log channel MODE changes and keep privilege prefixes in sync."""
        channel = event.target
        if not channel or channel[0] not in "#&!+" or not event.arguments:
            return

        mode_string, *parameters = event.arguments
        adding = True
        parameter_index = 0
        roster_changed = False

        for mode in mode_string:
            if mode == "+":
                adding = True
                continue
            if mode == "-":
                adding = False
                continue

            takes_argument = mode in self._MODES_WITH_ARGUMENT or (
                adding and mode in self._MODES_WITH_ARGUMENT_WHEN_SET
            )
            parameter = None
            if takes_argument and parameter_index < len(parameters):
                parameter = parameters[parameter_index]
                parameter_index += 1

            if mode in self._STATUS_PREFIXES and parameter:
                self._update_user_status(channel, parameter, mode, adding)
                roster_changed = True

        channel_key = self._channel_key(channel)
        self.channel_names.setdefault(channel_key, channel)
        if roster_changed:
            self._publish_channel_users(channel)

        setter = event.source.nick if event.source and event.source.nick else "Server"
        details = " ".join(event.arguments)
        self.app.handle_irc_message(
            datetime.now().strftime("%H:%M"),
            channel,
            setter,
            f"sets mode {details}",
            "italics",
            mark_unread=False,
        )

    def on_namreply(self, connection, event):
        channel = event.arguments[1]
        user_list = event.arguments[2].split()
        channel_key = self._channel_key(channel)

        self.app.ensure_channel_tab(channel)

        # A NAMES response can be split across multiple replies. Reset only at
        # the start of a response, then merge the following chunks.
        if channel_key not in self._names_in_progress:
            self.channel_users[channel_key] = set()
            self.channel_names[channel_key] = channel
            self._names_in_progress.add(channel_key)

        self.channel_users[channel_key].update(user_list)

    def on_endofnames(self, connection, event):
        for argument in event.arguments:
            if argument and argument[0] in "#&!+":
                channel_key = self._channel_key(argument)
                self._names_in_progress.discard(channel_key)
                self._publish_channel_users(argument)
                break

    def on_join(self, connection, event):
        sender = event.source.nick

        try:
            message = event.arguments[0]
        except IndexError:
            message = "has joined"

        channel = event.target
        channel_key = self._channel_key(channel)
        now = datetime.now()
        classes = "italics"

        self.app.ensure_channel_tab(channel)

        self.channel_names[channel_key] = channel
        self.channel_users.setdefault(channel_key, set()).add(sender)
        self._publish_channel_users(channel)

        if now.minute <= 9 and self.nickname != sender:
            self.app.handle_irc_message(
                f"{now.hour}:0{now.minute}",
                channel,
                sender,
                message,
                classes,
                mark_unread=False,
            )
        elif self.nickname != sender:
            self.app.handle_irc_message(
                f"{now.hour}:{now.minute}",
                channel,
                sender,
                message,
                classes,
                mark_unread=False,
            )

    def on_part(self, connection, event):
        nickname = event.source.nick
        if self._nickname_key(nickname) == self._nickname_key(self.nickname):
            return

        reason = event.arguments[0] if event.arguments else ""
        message = "has left"
        if reason:
            message += f" — {reason}"

        self._remove_user_from_channel(event.target, nickname)
        self.app.handle_irc_message(
            datetime.now().strftime("%H:%M"),
            event.target,
            nickname,
            message,
            "italics",
            mark_unread=False,
        )

    def on_currenttopic(self, connection, event):
        """Receive the topic sent by the server after joining a channel."""
        if len(event.arguments) >= 2:
            channel, topic = event.arguments[:2]
            self.app.update_channel_topic(channel, topic)

    def on_notopic(self, connection, event):
        """Record that a joined channel has no topic."""
        if event.arguments:
            self.app.update_channel_topic(event.arguments[0], "")

    def on_topic(self, connection, event):
        """Receive a topic change announced by a channel member."""
        if event.target and event.arguments:
            self.app.update_channel_topic(event.target, event.arguments[0])

    def on_nick(self, connection, event):
        old_nickname = event.source.nick
        new_nickname = event.target

        if not old_nickname or not new_nickname:
            return

        for channel_key, users in tuple(self.channel_users.items()):
            renamed = set()
            changed = False

            for member in users:
                if self._nickname_key(member) == self._nickname_key(old_nickname):
                    # Keep status prefixes such as @, +, %, and ~.
                    prefix_length = len(member) - len(member.lstrip("@+%&~"))
                    renamed.add(member[:prefix_length] + new_nickname)
                    changed = True
                else:
                    renamed.add(member)

            if not changed:
                continue

            self.channel_users[channel_key] = renamed
            channel = self.channel_names[channel_key]
            self._publish_channel_users(channel)

            self.app.handle_irc_message(
                datetime.now().strftime("%H:%M"),
                channel,
                old_nickname,
                f"is now known as {new_nickname}",
                "italics",
                mark_unread=False,
            )

        # Keep Textchat's locally stored nickname current if this was us.
        if self._nickname_key(old_nickname) == self._nickname_key(self.nickname):
            self.nickname = new_nickname

    def on_kick(self, connection, event):
        """Show a kick in the channel and update its member list."""
        if not event.arguments:
            return

        nickname = event.arguments[0]
        reason = event.arguments[1] if len(event.arguments) > 1 else ""
        kicker = event.source.nick if event.source else "Server"
        message = f"was kicked by {kicker}"
        if reason:
            message += f" — {reason}"
        message += f" ({event.target})"

        self._remove_user_from_channel(event.target, nickname)
        self.app.handle_irc_message(
            datetime.now().strftime("%H:%M"),
            event.target,
            nickname,
            message,
            "italics",
        )
        if self._nickname_key(nickname) == self._nickname_key(self.nickname):
            self.app.handle_local_kick(event.target, kicker, reason)

    def on_quit(self, connection, event):
        nickname = event.source.nick
        if self._nickname_key(nickname) == self._nickname_key(self.nickname):
            return

        reason = event.arguments[0] if event.arguments else ""
        message = "has quit"
        if reason:
            message += f" — {reason}"

        for channel_key, channel in tuple(self.channel_names.items()):
            users = self.channel_users.get(channel_key, set())
            if not any(
                self._nickname_key(user) == self._nickname_key(nickname)
                for user in users
            ):
                continue

            self._remove_user_from_channel(channel, nickname)
            self.app.handle_irc_message(
                datetime.now().strftime("%H:%M"),
                channel,
                nickname,
                message,
                "italics",
                mark_unread=False,
            )

    def on_disconnect(self, connection, event):
        self.stop()

import sys

from irc.client import InvalidCharacters
from irc.client import MessageTooLong
from irc.client import ServerNotConnectedError
from textchat.db.db import ChannelOperations
from textchat.utils.irc_message import format_ban_mask
from textchat.utils.irc_message import is_channel_name
from textchat.utils.irc_message import split_irc_message
from textchat.utils.irc_message import strip_status_prefixes


def _channel_ops():
    """Resolve ChannelOperations via textchat.client so test patches apply."""
    client_mod = sys.modules.get("textchat.client")
    cls = getattr(client_mod, "ChannelOperations", ChannelOperations)
    return cls()


class ClientCommandsMixin:
    """Slash-command interceptors and outgoing IRC command methods."""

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
        self.connection.kick(channel, strip_status_prefixes(nickname), reason)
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
        nickname = strip_status_prefixes(nickname)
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

    async def join_channel(self, channel: str, key: str = "") -> bool:
        """Join *channel*, persist it to the active profile, and open its tab."""
        channel = channel.strip()
        if not channel:
            return False

        if any(existing.casefold() == channel.casefold() for existing in self.channels):
            self.app.notify(f"Already in {channel}!")
            return False

        if key:
            self.connection.join(channel, key)
        else:
            self.connection.join(channel)
        self.channels.append(channel)

        await _channel_ops().add_channel_to_list(
            channel,
            self.app.active_server_id,
        )
        await self.app._ensure_channel_tab(channel)
        return True

    async def _intercept_join(self, message):
        command, _, rest = message.partition(" ")
        if command.casefold() != "/join":
            return False

        parts = rest.split(maxsplit=2)
        if not parts:
            self.app.notify("Usage: /join <channel> [key]")
            return True

        channel = parts[0]
        key = parts[1] if len(parts) > 1 else ""
        await self.join_channel(channel, key=key)
        return True

    async def _intercept_whois(self, message):
        command, _, nickname = message.partition(" ")
        if command != "/whois":
            return False

        if not nickname.strip():
            self.app.notify("Usage: /whois <nickname>")
            return True

        self.request_whois(nickname.strip())
        return True

    def _send_target_chunks(
        self, target: str, text: str, *, command_name: str = "PRIVMSG"
    ) -> list[str]:
        """Split *text* into IRC-safe chunks and send via PRIVMSG or NOTICE."""
        try:
            chunks = split_irc_message(target, text, command_name=command_name)
        except (MessageTooLong, InvalidCharacters):
            self.app.notify(
                "Message could not be sent: exceeds IRC 512-byte limit.",
                severity="warning",
            )
            return []

        sender = (
            self.connection.notice
            if command_name == "NOTICE"
            else self.connection.privmsg
        )
        sent: list[str] = []
        for chunk in chunks:
            try:
                sender(target, chunk)
            except ServerNotConnectedError:
                reconnect = getattr(self.app, "_request_reconnect", None)
                if callable(reconnect):
                    reconnect("Connection lost. Reconnecting… Message was not sent.")
                else:
                    self.app.notify(
                        "Connection lost. Message was not sent.",
                        severity="warning",
                    )
                break
            except (MessageTooLong, InvalidCharacters):
                self.app.notify(
                    "Message could not be sent: exceeds IRC 512-byte limit.",
                    severity="warning",
                )
                break
            sent.append(chunk)
        return sent

    async def _intercept_msg(self, message):
        """Send a direct message from ``/msg <nickname> <message>``."""
        command, _, rest = message.partition(" ")
        if command.casefold() != "/msg":
            return False

        nickname, separator, private_message = rest.strip().partition(" ")
        nickname = strip_status_prefixes(nickname)
        private_message = private_message.lstrip()
        if not nickname or not separator or not private_message:
            self.app.notify("Usage: /msg <nickname> <message>")
            return True

        for chunk in self._send_target_chunks(nickname, private_message):
            await self.app.display_sent_private_message(nickname, chunk)
        return True

    async def _intercept_notice(self, message):
        """Send an IRC NOTICE from ``/notice <target> <message>``."""
        command, _, rest = message.partition(" ")
        if command.casefold() != "/notice":
            return False

        target, separator, notice_text = rest.strip().partition(" ")
        if target and target[0] not in "#&!+":
            target = strip_status_prefixes(target)
        notice_text = notice_text.lstrip()
        if not target or not separator or not notice_text:
            self.app.notify("Usage: /notice <target> <message>")
            return True

        sent_chunks = self._send_target_chunks(
            target, notice_text, command_name="NOTICE"
        )
        if not sent_chunks or self.supports_echo_message:
            return True

        now = self._format_datetime()
        for chunk in sent_chunks:
            if target[0] in "#&!+":
                self.app.handle_irc_message(
                    now,
                    target,
                    self.nickname,
                    f"(notice) {chunk}",
                    "italics",
                    mark_unread=False,
                    scroll_to_end=True,
                    allow_highlight=False,
                )
            else:
                await self.app.display_sent_private_message(target, f"(notice) {chunk}")
        return True

    def set_topic(self, channel: str, new_topic: str | None = None) -> None:
        """Query, set, or clear a channel topic via IRC TOPIC."""
        if new_topic is None:
            self.connection.topic(channel)
        elif new_topic == "":
            self.connection.send_items("TOPIC", channel, ":")
        else:
            self.connection.topic(channel, new_topic)

    def set_away(self, reason: str = "Away") -> None:
        """Mark the local user away with an optional reason."""
        away_reason = reason.strip() or "Away"
        self.connection.send_items("AWAY", f":{away_reason}")
        self.away_users[self._nickname_key(self.nickname)] = away_reason

    def clear_away(self) -> None:
        """Clear away status via a bare AWAY command."""
        self.connection.send_items("AWAY")
        self.away_users.pop(self._nickname_key(self.nickname), None)

    def request_list(self, pattern: str = "", *, suppress_status: bool = False) -> None:
        """Request a server channel list, optionally suppressing Status output."""
        clean = pattern.strip()
        self._list_browser_active = bool(suppress_status)
        if suppress_status:
            self._list_browser_last_update = 0.0
        self.connection.list([clean] if clean else None)

    def request_channel_browser_list(self, pattern: str = "") -> str:
        """Request a safe, Status-quiet channel list for the modal browser."""
        clean = pattern.strip()
        if clean:
            if not any(ch in clean for ch in "*?#&><!"):
                query = f"*{clean}*"
            else:
                query = clean
        else:
            elist = getattr(self, "isupport", {}).get("ELIST", "").upper()
            query = ">5" if "U" in elist else ""

        self.request_list(query, suppress_status=True)
        return query

    def send_mode(self, target: str, modes: str = "") -> None:
        """Query or set channel/user IRC modes."""
        clean_target = target.strip()
        if not is_channel_name(clean_target):
            clean_target = strip_status_prefixes(clean_target)
        clean_modes = modes.strip()
        if clean_modes:
            self.connection.mode(clean_target, clean_modes)
        else:
            self.connection.send_items("MODE", clean_target)

    def ban_user(self, channel: str, target_or_mask: str) -> str:
        """Add a channel ban (+b) for a nickname or hostmask and return the mask."""
        mask = format_ban_mask(target_or_mask)
        if mask:
            self.connection.mode(channel, f"+b {mask}")
        return mask

    def unban_user(self, channel: str, target_or_mask: str) -> str:
        """Remove a channel ban (-b) for a nickname or hostmask and return the mask."""
        mask = format_ban_mask(target_or_mask)
        if mask:
            self.connection.mode(channel, f"-b {mask}")
        return mask

    def request_banlist(self, channel: str) -> None:
        """Request the server ban list (+b) for *channel*."""
        self.connection.mode(channel, "b")

    def request_names(self, channel: str | None = None) -> None:
        """Refresh NAMES roster for *channel* or all joined channels."""
        clean = channel.strip() if channel else ""
        self.connection.names([clean] if clean else None)

    def send_ctcp(self, target: str, command: str, argument: str = "") -> None:
        """Send a CTCP query (e.g. VERSION, PING, TIME) to *target*."""
        clean_target = target.strip()
        if not is_channel_name(clean_target):
            clean_target = strip_status_prefixes(clean_target)
        clean_cmd = command.strip().upper()
        clean_arg = argument.strip()
        payload = (
            f"\x01{clean_cmd} {clean_arg}\x01" if clean_arg else f"\x01{clean_cmd}\x01"
        )
        self.connection.privmsg(clean_target, payload)

    def send_raw_line(self, line: str) -> None:
        """Send a raw IRC protocol line directly over the connection."""
        self.connection.send_raw(line)

    def send_private_message(self, target, message):
        self._send_target_chunks(target, message)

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

        await _channel_ops().delete_channel(channel, self.app.active_server_id)
        await self.app._close_channel_tab(channel)
        self.app.remove_from_tree(channel)

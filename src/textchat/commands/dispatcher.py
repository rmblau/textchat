import asyncio

from irc.client import InvalidCharacters
from irc.client import MessageTooLong
from irc.client import ServerNotConnectedError
from textchat.screens.irc import IRCScreen
from textchat.utils.irc_message import is_channel_name
from textchat.utils.irc_message import normalize_ignore_mask
from textchat.utils.irc_message import split_irc_message
from textchat.utils.irc_message import strip_status_prefixes
from textchat.widgets.chatmessage import ChatMessage
from textchat.widgets.input import ChatInput
from textual.css.query import NoMatches
from textual.widgets import TabbedContent
from textual.widgets import TabPane


COMMAND_HELP = (
    ("/join", "/join <channel> [key] — Join a channel"),
    ("/part", "/part [channel] — Leave the active or named channel"),
    ("/topic", "/topic [channel] [text] — View or change channel topic"),
    ("/msg", "/msg <nickname> <message> — Send a private message"),
    ("/notice", "/notice <target> <message> — Send an IRC NOTICE"),
    ("/me", "/me <action> — Send an action message"),
    ("/nick", "/nick <nickname> — Change your nickname"),
    ("/away", "/away [reason] — Mark yourself away"),
    ("/back", "/back — Clear away status"),
    ("/whois", "/whois <nickname> — Show user information"),
    ("/whowas", "/whowas <nickname> — Show recent user history"),
    ("/query", "/query <nickname> [message] — Open a private message tab"),
    ("/invite", "/invite <nickname> [channel] — Invite a user to a channel"),
    ("/kick", "/kick [channel] <nickname> [reason] — Kick a user"),
    ("/mode", "/mode [target] [modes] — View or change channel/user modes"),
    ("/ban", "/ban [channel] <nick|mask> — Ban a user or hostmask"),
    ("/unban", "/unban [channel] <nick|mask> — Remove a channel ban"),
    ("/banlist", "/banlist [channel] — Show channel bans"),
    ("/names", "/names [channel] — Refresh channel user list"),
    ("/list", "/list [pattern] — List server channels in Status"),
    ("/channels", "/channels [pattern] — Open interactive channel browser"),
    ("/ctcp", "/ctcp <target> <command> [args] — Send a CTCP request"),
    ("/ignore", "/ignore [mask] — Ignore or list ignored nicknames/masks"),
    ("/unignore", "/unignore <mask> — Remove a nickname/mask from ignore list"),
    ("/raw", "/raw <line> — Send a raw IRC command"),
    ("/quote", "/quote <line> — Alias for /raw"),
    ("/clear", "/clear — Clear messages in the active tab"),
    ("/close", "/close — Close the active tab without parting"),
    ("/help", "/help [command] — Show available commands"),
    ("/reconnect", "/reconnect — Reconnect to the current server"),
    ("/disconnect", "/disconnect [reason] — Disconnect cleanly and keep tabs"),
)

DISCONNECTED_COMMANDS = frozenset(
    {
        "/close",
        "/reconnect",
        "/disconnect",
        "/clear",
        "/help",
        "/ignore",
        "/unignore",
    }
)


class SlashCommandMixin:
    """Slash-command dispatch and outgoing chat message/action handlers."""

    COMMAND_HELP = COMMAND_HELP
    _DISCONNECTED_COMMANDS = DISCONNECTED_COMMANDS

    def _run_connection_command(self, action) -> None:
        """Run a synchronous connection method, reconnecting if the socket closed."""
        try:
            action()
        except ServerNotConnectedError:
            self._request_reconnect(
                "Connection lost. Reconnecting… Command was not sent."
            )

    async def part_current_channel(self) -> None:
        """Part the active IRC channel, but never treat a PM as a channel."""
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        active_pane = tabbed_content.active_pane
        channel = active_pane.name if active_pane is not None else None

        if not channel or channel[0] not in "#&!+":
            self.notify("/part must be used from a channel tab")
            return

        await self.irc_client.part_channel(channel)

    def request_whois(self, nickname) -> None:
        self.irc_client.request_whois(nickname)

    async def kick_from_current_channel(self, argument: str) -> None:
        tabbed = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        pane = tabbed.active_pane
        channel = pane.name if pane else None

        if not channel or channel[0] not in "#&!+":
            self.notify("/kick must be used from a channel tab")
            return

        nickname, _, reason = argument.strip().partition(" ")
        if not nickname:
            self.notify("Usage: /kick <nickname> [reason]")
            return

        self.irc_client.connection.kick(
            channel,
            strip_status_prefixes(nickname),
            reason.strip(),
        )

    async def invite_to_channel(self, argument: str) -> None:
        """Send an IRC INVITE for ``/invite <nickname> [channel]``."""
        parts = argument.split()
        if not parts:
            self.notify("Usage: /invite <nickname> [channel]")
            return

        if len(parts) == 1:
            tabbed = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
            pane = tabbed.active_pane
            channel = pane.name if pane else None
            if not channel or channel[0] not in "#&!+":
                self.notify("Usage: /invite <nickname> <channel>")
                return
            nickname = parts[0]
        elif len(parts) == 2:
            nickname, channel = parts
        else:
            self.notify("Usage: /invite <nickname> [channel]")
            return

        try:
            await self.irc_client._intercept_invite(f"/invite {nickname} {channel}")
        except ServerNotConnectedError:
            self._request_reconnect(
                "Connection lost. Reconnecting… Invite was not sent."
            )

    async def _handle_topic_command(self, argument: str) -> None:
        """Handle ``/topic [channel] [text]`` from chat or the active channel tab."""
        if argument.startswith(("#", "&", "!", "+")):
            channel, separator, topic_text = argument.partition(" ")
            new_topic = topic_text.strip() if separator and topic_text.strip() else None
        else:
            try:
                pane = (
                    self.get_screen("irc", IRCScreen)
                    .query_one(TabbedContent)
                    .active_pane
                )
            except NoMatches:
                pane = None
            channel = pane.name if pane else None
            if not channel or channel[0] not in "#&!+":
                self.notify("Usage: /topic <#channel> [new topic]")
                return
            new_topic = argument or None

        if new_topic is not None and not self.can_edit_topic(channel):
            self.notify(
                f"Cannot edit topic in {channel}: +o or +O required.",
                severity="warning",
            )
            return

        self._run_connection_command(
            lambda: self.irc_client.set_topic(channel, new_topic)
        )

    async def clear_current_tab(self) -> None:
        """Clear all rendered messages in the active conversation tab."""
        try:
            pane = (
                self.get_screen("irc", IRCScreen).query_one(TabbedContent).active_pane
            )
        except NoMatches:
            return
        if pane is None:
            return

        self._clear_search_highlights()
        self._clear_unread_marker(pane)
        for message_widget in list(pane.query(ChatMessage)):
            await message_widget.remove()

    async def show_help(self, topic: str = "") -> None:
        """Display slash command usage lines in the active tab."""
        lines: list[str]
        if topic:
            needle = f"/{topic.lstrip('/').casefold()}"
            lines = [desc for cmd, desc in self.COMMAND_HELP if cmd == needle]
            if not lines:
                self.notify(f"Unknown command: {needle}")
                return
        else:
            lines = [desc for _, desc in self.COMMAND_HELP]

        try:
            tabbed = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
            pane = tabbed.active_pane or await self._ensure_server_status_tab()
        except NoMatches:
            pane = None

        if pane is None:
            self.notify("\n".join(lines))
            return

        now = self.format_timestamp()
        last_label = None
        for line in lines:
            last_label = self._message_label(f"{now} {line}", classes="italics")
            pane.mount(last_label)
        self._trim_scrollback(pane)
        if last_label is not None and tabbed.active_pane is pane:
            last_label.call_after_refresh(self._scroll_tab_to_end, tabbed, pane)

    def _active_pane(self) -> TabPane | None:
        try:
            return (
                self.get_screen("irc", IRCScreen).query_one(TabbedContent).active_pane
            )
        except NoMatches:
            return None

    def _active_channel_name(self) -> str | None:
        pane = self._active_pane()
        channel = pane.name if pane is not None else None
        return channel if is_channel_name(channel) else None

    def _resolve_channel_and_target(
        self, argument: str, usage: str
    ) -> tuple[str, str] | None:
        """Split optional ``#channel <target>`` or fall back to the active channel."""
        parts = argument.split(maxsplit=1)
        if not parts:
            self.notify(usage)
            return None
        if is_channel_name(parts[0]):
            if len(parts) < 2 or not parts[1].strip():
                self.notify(usage)
                return None
            return parts[0], parts[1].strip()
        channel = self._active_channel_name()
        if channel is None:
            self.notify(usage)
            return None
        return channel, argument.strip()

    async def _handle_mode_command(self, stripped: str) -> None:
        """Handle ``/mode [target] [modes]`` for channels and user modes."""
        if not stripped:
            channel = self._active_channel_name()
            target = channel or self.irc_client.nickname
            self._run_connection_command(lambda: self.irc_client.send_mode(target))
            return

        first, _, rest = stripped.partition(" ")
        if first[0] in "+-":
            channel = self._active_channel_name()
            if channel is None:
                self.notify("Usage: /mode <target> <modes>")
                return
            self._run_connection_command(
                lambda: self.irc_client.send_mode(channel, stripped)
            )
            return

        self._run_connection_command(
            lambda: self.irc_client.send_mode(first, rest.strip())
        )

    async def _handle_ban_command(self, stripped: str, *, ban: bool) -> None:
        cmd_name = "/ban" if ban else "/unban"
        resolved = self._resolve_channel_and_target(
            stripped, f"Usage: {cmd_name} [channel] <nick|mask>"
        )
        if resolved is None:
            return
        channel, target_or_mask = resolved
        target_token = target_or_mask.split(maxsplit=1)[0]
        action = (
            (lambda: self.irc_client.ban_user(channel, target_token))
            if ban
            else (lambda: self.irc_client.unban_user(channel, target_token))
        )
        self._run_connection_command(action)

    async def _handle_banlist_command(self, stripped: str) -> None:
        channel = (
            stripped.split(maxsplit=1)[0] if stripped else self._active_channel_name()
        )
        if not is_channel_name(channel):
            self.notify("Usage: /banlist <#channel>")
            return
        self._run_connection_command(lambda: self.irc_client.request_banlist(channel))

    async def _handle_query_command(self, stripped: str) -> None:
        if not stripped:
            self.notify("Usage: /query <nickname> [message]")
            return
        nickname, _, message = stripped.partition(" ")
        clean_nick = strip_status_prefixes(nickname)
        if not clean_nick:
            self.notify("Usage: /query <nickname> [message]")
            return
        await self.ensure_private_tab(clean_nick, activate=True)
        if message.strip():
            for chunk in self.irc_client._send_target_chunks(
                clean_nick, message.strip()
            ):
                await self.display_sent_private_message(clean_nick, chunk)

    async def _handle_names_command(self, stripped: str) -> None:
        channel = (
            stripped.split(maxsplit=1)[0] if stripped else self._active_channel_name()
        )
        if stripped and not is_channel_name(channel):
            self.notify("Usage: /names [#channel]")
            return
        self._run_connection_command(lambda: self.irc_client.request_names(channel))

    async def _handle_whowas_command(self, stripped: str) -> None:
        nickname = (
            strip_status_prefixes(stripped.split(maxsplit=1)[0]) if stripped else ""
        )
        if not nickname:
            self.notify("Usage: /whowas <nickname>")
            return
        self._run_connection_command(lambda: self.irc_client.request_whowas(nickname))

    async def _handle_ctcp_command(self, stripped: str) -> None:
        parts = stripped.split(maxsplit=2)
        if len(parts) < 2:
            self.notify("Usage: /ctcp <target> <command> [args]")
            return
        target = parts[0]
        ctcp_cmd = parts[1]
        argument = parts[2] if len(parts) == 3 else ""
        self._run_connection_command(
            lambda: self.irc_client.send_ctcp(target, ctcp_cmd, argument)
        )

    async def _handle_raw_command(self, stripped: str) -> None:
        if not stripped:
            self.notify("Usage: /raw <irc protocol line>")
            return
        self._run_connection_command(lambda: self.irc_client.send_raw_line(stripped))

    async def _persist_ignore_masks(self, masks: list[str]) -> list[str]:
        ops = getattr(self, "channel_ops", None)
        if ops is not None and hasattr(ops, "save_ignore_list"):
            try:
                saved = await ops.save_ignore_list(masks)
                self.ignore_masks = saved
                return saved
            except Exception:
                pass
        self.ignore_masks = list(masks)
        return self.ignore_masks

    async def _handle_ignore_command(self, stripped: str) -> None:
        current = list(getattr(self, "ignore_masks", []) or [])
        if not stripped:
            if not current:
                self.notify("Ignore list is empty.")
            else:
                self.notify(f"Ignored: {', '.join(current)}")
            return
        mask = normalize_ignore_mask(stripped.split(maxsplit=1)[0])
        if not mask:
            self.notify("Usage: /ignore [mask]")
            return
        if any(existing.casefold() == mask.casefold() for existing in current):
            self.notify(f"Already ignoring {mask}.")
            return
        current.append(mask)
        saved = await self._persist_ignore_masks(current)
        self.ignore_masks = saved
        self.notify(f"Ignoring {mask}.")

    async def _handle_unignore_command(self, stripped: str) -> None:
        if not stripped:
            self.notify("Usage: /unignore <mask>")
            return
        mask = normalize_ignore_mask(stripped.split(maxsplit=1)[0])
        current = list(getattr(self, "ignore_masks", []) or [])
        remaining = [item for item in current if item.casefold() != mask.casefold()]
        if len(remaining) == len(current):
            self.notify(f"{mask} is not on the ignore list.")
            return
        await self._persist_ignore_masks(remaining)
        self.notify(f"Removed {mask} from ignore list.")

    async def _handle_local_command(self, command: str, stripped: str) -> None:
        """Execute commands that do not require an active IRC connection."""
        local_handlers = {
            "/close": self.action_close_current_tab,
            "/clear": self.clear_current_tab,
            "/help": lambda: self.show_help(stripped),
            "/reconnect": self.reconnect_current_server,
            "/disconnect": lambda: self.disconnect_current_server(stripped),
            "/ignore": lambda: self._handle_ignore_command(stripped),
            "/unignore": lambda: self._handle_unignore_command(stripped),
        }
        await local_handlers[command]()

    async def _handle_chat_command(self, message) -> None:
        """Dispatch commands handled by Textchat itself."""
        raw_command, _, argument = message.partition(" ")
        command = raw_command.casefold()
        stripped = argument.strip()

        if command in self._DISCONNECTED_COMMANDS:
            await self._handle_local_command(command, stripped)
            return

        if getattr(self, "irc_client", None) is None:
            self.notify("Not connected to a server.", severity="warning")
            return

        connected_handlers = {
            "/join": lambda: self.irc_client._intercept_join(message),
            "/part": (
                (lambda: self.irc_client._intercept_part(message))
                if stripped
                else self.part_current_channel
            ),
            "/topic": lambda: self._handle_topic_command(stripped),
            "/whois": lambda: self.irc_client._intercept_whois(message),
            "/whowas": lambda: self._handle_whowas_command(stripped),
            "/query": lambda: self._handle_query_command(stripped),
            "/kick": (
                (lambda: self.irc_client._intercept_kick(message))
                if stripped.startswith(("#", "&", "!", "+"))
                else (lambda: self.kick_from_current_channel(argument))
            ),
            "/invite": lambda: self.invite_to_channel(argument),
            "/mode": lambda: self._handle_mode_command(stripped),
            "/ban": lambda: self._handle_ban_command(stripped, ban=True),
            "/unban": lambda: self._handle_ban_command(stripped, ban=False),
            "/banlist": lambda: self._handle_banlist_command(stripped),
            "/names": lambda: self._handle_names_command(stripped),
            "/nick": lambda: self.irc_client._intercept_nick(message),
            "/me": lambda: self._send_action(stripped),
            "/msg": lambda: self.irc_client._intercept_msg(message),
            "/notice": lambda: self.irc_client._intercept_notice(message),
            "/away": lambda: self._run_connection_command(
                lambda: self.irc_client.set_away(stripped)
            ),
            "/back": lambda: self._run_connection_command(self.irc_client.clear_away),
            "/list": lambda: self._run_connection_command(
                lambda: self.irc_client.request_list(stripped)
            ),
            "/channels": lambda: self.open_channel_browser(stripped),
            "/ctcp": lambda: self._handle_ctcp_command(stripped),
            "/raw": lambda: self._handle_raw_command(stripped),
            "/quote": lambda: self._handle_raw_command(stripped),
        }
        handler = connected_handlers.get(command)
        if handler is None:
            self.notify(f"Unknown command: {command}. Type /help for commands.")
            return

        result = handler()
        if asyncio.iscoroutine(result):
            await result

    def _append_sent_chunk(self, pane: TabPane, chunk: str, *, is_action: bool) -> None:
        """Render one locally sent chunk unless echo-message handles it."""
        if getattr(self.irc_client, "supports_echo_message", False):
            return
        now = self.format_timestamp()
        if is_action:
            label = self._message_label(
                f"{now} * {self.irc_client.nickname} {chunk}",
                classes="italics",
            )
        else:
            label = self._message_label(f"{now} <{self.irc_client.nickname}> {chunk}")
        self._append_message(pane, label, scroll_to_end=True)

    async def _send_to_active_tab(self, text: str, *, is_action: bool = False) -> None:
        """Split and send text or a CTCP ACTION to the active tab."""
        try:
            self.tab = (
                self.get_screen("irc", IRCScreen).query_one(TabbedContent).active_pane
            )
        except NoMatches:
            return

        if self.tab is None or not self.tab.name:
            return
        self._clear_unread_marker(self.tab)
        if self.tab.id == self.SERVER_STATUS_TAB_ID:
            self.notify("Use /commands here, or switch to a channel or PM tab to chat.")
            return

        target = self.tab.name.replace("@", "").replace("+", "")
        noun = "Action" if is_action else "Message"
        try:
            chunks = split_irc_message(target, text, is_action=is_action)
        except (MessageTooLong, InvalidCharacters):
            self.notify(
                f"{noun} could not be sent: exceeds IRC 512-byte limit.",
                severity="warning",
            )
            return

        sender = (
            self.irc_client.connection.action
            if is_action
            else self.irc_client.connection.privmsg
        )
        for index, chunk in enumerate(chunks):
            try:
                sender(target, chunk)
            except ServerNotConnectedError:
                detail = (
                    f"{noun} partially sent before connection was lost."
                    if index > 0
                    else f"{noun} was not sent."
                )
                self._request_reconnect(f"Connection lost. Reconnecting… {detail}")
                return
            except (MessageTooLong, InvalidCharacters):
                self.notify(
                    f"{noun} could not be sent: exceeds IRC 512-byte limit.",
                    severity="warning",
                )
                return

            self._append_sent_chunk(self.tab, chunk, is_action=is_action)

    async def _send_plain_message(self, message) -> None:
        """Send and render a non-command message in the active tab."""
        await self._send_to_active_tab(message, is_action=False)

    async def display_sent_private_message(self, nickname: str, message: str) -> None:
        """Open a direct-message tab and display a successfully sent message."""
        pane = await self.ensure_private_tab(nickname, activate=True)
        if pane is None or getattr(self.irc_client, "supports_echo_message", False):
            return
        now = self.format_timestamp()
        self._append_message(
            pane,
            self._message_label(f"{now} <{self.irc_client.nickname}> {message}"),
            scroll_to_end=True,
        )

    async def _send_action(self, action: str) -> None:
        """Send an IRC CTCP ACTION and show it in the active conversation."""
        if not action:
            self.notify("Usage: /me <action>")
            return

        await self._send_to_active_tab(action, is_action=True)

    async def _handle_input_submission(self, event) -> None:
        """Handle ChatInput Enter submissions for commands and plain chat."""
        if not isinstance(event.input, ChatInput):
            return
        try:
            chat_input = self.get_screen("irc", IRCScreen).query_one(ChatInput)
        except NoMatches:
            return

        message = event.value.strip()
        if not message:
            chat_input.value = ""
            return

        command = message.split(maxsplit=1)[0].casefold()
        if (
            getattr(self, "connection_lost", False)
            and command not in self._DISCONNECTED_COMMANDS
        ):
            self.notify(
                "Disconnected. Click Reconnect to rejoin.",
                title="Disconnected",
                severity="warning",
            )
            return

        chat_input.record_history(message)
        chat_input.value = ""
        if command in self.action_list:
            await self._handle_chat_command(message)
        elif command.startswith("/"):
            self.notify(f"Unknown command: {command}. Type /help for commands.")
        else:
            await self._send_plain_message(message)

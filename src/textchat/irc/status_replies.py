import time

INFO_NUMERIC_EVENTS = (
    "yourhost",
    "created",
    "luserclient",
    "luserme",
    "motdstart",
    "motd",
    "motd2",
    "endofmotd",
    "nomotd",
    "nowaway",
    "unaway",
    "liststart",
    "listend",
)

ERROR_NUMERIC_DEFAULTS = {
    "nosuchserver": "No such server",
    "nosuchchannel": "No such channel",
    "cannotsendtochan": "Cannot send to channel",
    "toomanychannels": "You have joined too many channels",
    "wasnosuchnick": "There was no such nickname",
    "norecipient": "No recipient given",
    "notexttosend": "No text to send",
    "nonicknamegiven": "No nickname given",
    "erroneusnickname": "Erroneous nickname",
    "nickcollision": "Nickname collision",
    "usernotinchannel": "User is not on that channel",
    "notonchannel": "You're not on that channel",
    "useronchannel": "User is already on channel",
    "notregistered": "You have not registered",
    "yourebannedcreep": "You are banned from this server",
    "channelisfull": "Cannot join channel (+l)",
    "unknownmode": "Unknown mode flag",
    "inviteonlychan": "Cannot join channel (+i)",
    "bannedfromchan": "Cannot join channel (+b)",
    "badchannelkey": "Cannot join channel (+k)",
    "badchanmask": "Bad channel mask",
    "nochanmodes": "Channel doesn't support modes",
    "banlistfull": "Channel ban list is full",
    "noprivileges": "Permission Denied — You're not an IRC operator",
    "chanoprivsneeded": "You're not a channel operator",
    "uniqopprivsneeded": "You're not the original channel operator",
    "umodeunknownflag": "Unknown MODE flag",
    "nicklocked": "Your nickname is locked",
}


class ServerRepliesMixin:
    """Server welcome, MOTD, LIST, notices, and IRC error numeric handlers."""

    _INFO_NUMERIC_EVENTS = INFO_NUMERIC_EVENTS
    _ERROR_NUMERIC_DEFAULTS = ERROR_NUMERIC_DEFAULTS
    _LIST_PROGRESS_INTERVAL = 0.25

    def on_featurelist(self, connection, event):
        """Record RPL_ISUPPORT (005) tokens such as ELIST and SAFELIST."""
        isupport = getattr(self, "isupport", None)
        if isupport is None:
            isupport = {}
            self.isupport = isupport
        arguments = getattr(event, "arguments", None) or []
        for token in arguments[:-1] if len(arguments) > 1 else arguments:
            if not isinstance(token, str) or " " in token or not token:
                continue
            key, sep, value = token.partition("=")
            isupport[key.upper()] = value if sep else ""

    def on_unknowncommand(self, connection, event):
        """Clear CAP negotiation state on legacy servers or log ERR_UNKNOWNCOMMAND."""
        if (
            self._cap_in_progress
            and event.arguments
            and event.arguments[0].upper() == "CAP"
        ):
            self._cap_in_progress = False
            return
        self._handle_numeric_error(event, "Unknown command")

    def _event_source_name(self, event) -> str:
        """Return a readable server or sender name for status messages."""
        source = getattr(event, "source", None)
        nick = getattr(source, "nick", None) if source else None
        return nick or self.server_name

    def _emit_server_status(
        self,
        source: str,
        message: str,
        event=None,
        *,
        classes: str | None = "italics",
        mark_unread: bool = False,
        notify_severity: str | None = None,
    ) -> None:
        """Send a status, MOTD, notice, or error line to the server Status tab."""
        handler = getattr(self.app, "handle_server_status", None)
        if callable(handler):
            if event is not None:
                timestamp, _, _ = self._format_event_time(event)
            else:
                timestamp = self._format_datetime()
            handler(
                timestamp,
                source,
                message,
                classes=classes,
                mark_unread=mark_unread,
                notify_severity=notify_severity,
            )
        elif notify_severity is not None:
            self.app.notify(message, severity=notify_severity)

    def _handle_server_info(self, event) -> None:
        """Log informational numeric replies such as MOTD and host banners."""
        arguments = [arg for arg in (getattr(event, "arguments", None) or []) if arg]
        if not arguments:
            return
        self._emit_server_status(
            self._event_source_name(event),
            " ".join(arguments),
            event,
            classes="italics",
            mark_unread=False,
        )

    def _format_numeric_error(self, event, default_message: str) -> str:
        """Format an IRC numeric error payload cleanly."""
        arguments = [arg for arg in (getattr(event, "arguments", None) or []) if arg]
        if not arguments:
            return default_message
        if len(arguments) == 1:
            if arguments[0][0] in "#&!+":
                return f"{arguments[0]}: {default_message}"
            return arguments[0]
        target = " ".join(arguments[:-1])
        return f"{target}: {arguments[-1]}"

    def _handle_numeric_error(self, event, default_message: str) -> None:
        """Log an IRC error numeric to the Status tab and warn the user."""
        message = self._format_numeric_error(event, default_message)
        self._emit_server_status(
            self._event_source_name(event),
            message,
            event,
            classes="italics",
            mark_unread=True,
            notify_severity="warning",
        )

    def on_welcome(self, connection, event):
        self._cap_in_progress = False
        self._welcomed = True
        self._nick_retry_count = 0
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

        restored = getattr(self.app, "handle_connection_restored", None)
        if callable(restored):
            restored()

        if getattr(event, "arguments", None):
            self._emit_server_status(
                self._event_source_name(event),
                " ".join(arg for arg in event.arguments if arg),
                event,
                classes="italics",
                mark_unread=False,
            )

        for channel in self.channels:
            connection.join(channel)

        self._schedule_connected_notice()

    def on_nicknameinuse(self, connection, event):
        """Log ERR_NICKNAMEINUSE and try an alternate nick during registration."""
        self._handle_numeric_error(event, "Nickname is already in use")
        if self._welcomed or self._nick_retry_count >= 3:
            return

        arguments = getattr(event, "arguments", None) or []
        attempted = (
            arguments[0] if len(arguments) >= 2 and arguments[0] else self.nickname
        )
        nick_fn = getattr(connection, "nick", None)
        if callable(nick_fn) and attempted:
            self._nick_retry_count += 1
            nick_fn(f"{attempted}_")

    def on_error(self, connection, event):
        """Log fatal server ERROR notices to the Status tab and notify."""
        arguments = [arg for arg in (getattr(event, "arguments", None) or []) if arg]
        detail = " ".join(arguments) or getattr(event, "target", None) or "Server error"
        self._emit_server_status(
            self._event_source_name(event),
            detail,
            event,
            classes="italics",
            mark_unread=True,
            notify_severity="error",
        )

    def _is_server_notice(self, event) -> bool:
        """Return True when a privnotice came from the IRC server rather than a user."""
        source = getattr(event, "source", None)
        source_nick = getattr(source, "nick", None) if source else None
        target = getattr(event, "target", None)
        has_user_or_host = bool(
            getattr(source, "user", None) or getattr(source, "host", None)
        )
        if not source_nick:
            return True
        if target in ("*", "AUTH", "auth"):
            return True
        return "." in source_nick and not has_user_or_host

    def on_privnotice(self, connection, event):
        """Route server notices to the Status tab and service/user notices to PMs."""
        if not getattr(event, "arguments", None):
            return
        if self._is_server_notice(event):
            self._emit_server_status(
                self._event_source_name(event),
                event.arguments[0],
                event,
                classes="italics",
                mark_unread=True,
            )
            return
        self._handle_private_message(event)

    def on_pubnotice(self, connection, event):
        """Display channel NOTICE messages in the target channel tab."""
        if not getattr(event, "arguments", None) or not getattr(event, "target", None):
            return
        is_ignored = getattr(self, "_is_event_ignored", None)
        if callable(is_ignored) and is_ignored(event):
            return
        channel = event.target
        message = event.arguments[0]
        sender = self._event_source_name(event)
        timestamp, event_dt, from_server = self._format_event_time(event)
        is_self = self._nickname_key(sender) == self._nickname_key(self.nickname)
        self.app.handle_irc_message(
            timestamp,
            channel,
            sender,
            f"(notice) {message}",
            classes="italics",
            mark_unread=not is_self,
            scroll_to_end=(
                self._is_live_echo(event_dt, from_server) if is_self else False
            ),
            allow_highlight=not is_self,
        )

    def on_notice(self, connection, event):
        """Dispatch direct NOTICE events to channel or private/server handling."""
        target = getattr(event, "target", None)
        if target and target[0] in "#&!+":
            self.on_pubnotice(connection, event)
        else:
            self.on_privnotice(connection, event)

    def on_liststart(self, connection, event):
        """Reset cached /LIST entries and optionally log the start banner."""
        self._channel_list_entries = []
        self._list_browser_last_update = 0.0
        if not getattr(self, "_list_browser_active", False):
            self._handle_server_info(event)

    def on_list(self, connection, event):
        """Cache RPL_LIST (322) entries and stream throttled browser updates."""
        arguments = getattr(event, "arguments", None) or []
        if not arguments:
            return
        channel = arguments[0]
        count = arguments[1] if len(arguments) > 1 else "?"
        topic = arguments[2] if len(arguments) > 2 else ""
        entries = getattr(self, "_channel_list_entries", None)
        if entries is None:
            entries = []
            self._channel_list_entries = entries
        entries.append((channel, count, topic))

        if getattr(self, "_list_browser_active", False):
            now = time.monotonic()
            last = getattr(self, "_list_browser_last_update", 0.0)
            if now - last >= self._LIST_PROGRESS_INTERVAL:
                self._list_browser_last_update = now
                progress = getattr(self.app, "handle_channel_list_progress", None)
                if callable(progress):
                    progress(list(entries))
            return

        line = f"{channel} ({count} users)"
        if topic:
            line += f": {topic}"
        self._emit_server_status(
            self._event_source_name(event),
            line,
            event,
            classes="italics",
            mark_unread=True,
        )

    def on_listend(self, connection, event):
        """Finalize /LIST and notify any open channel browser modal."""
        was_browser = bool(getattr(self, "_list_browser_active", False))
        self._list_browser_active = False
        if not was_browser:
            self._handle_server_info(event)
        handler = getattr(self.app, "handle_channel_list_complete", None)
        if callable(handler):
            handler(list(getattr(self, "_channel_list_entries", [])))

    def on_channelmodeis(self, connection, event):
        """Display RPL_CHANNELMODEIS (324) modes in the channel or Status tab."""
        arguments = getattr(event, "arguments", None) or []
        if not arguments:
            return
        channel = arguments[0]
        modes = " ".join(arguments[1:]).strip()
        summary = f"modes {modes}" if modes else "has no modes set"
        self._emit_channel_or_status(channel, summary, event, mark_unread=False)

    def _emit_channel_or_status(
        self, channel: str, message: str, event, *, mark_unread: bool = False
    ) -> None:
        timestamp, _, _ = self._format_event_time(event)
        if self._channel_key(channel) in getattr(self, "channel_names", {}):
            self.app.handle_irc_message(
                timestamp,
                channel,
                self._event_source_name(event),
                message,
                "italics",
                mark_unread=mark_unread,
                allow_highlight=False,
            )
        else:
            self._emit_server_status(
                self._event_source_name(event),
                f"{channel} {message}",
                event,
                classes="italics",
                mark_unread=mark_unread,
            )

    def on_banlist(self, connection, event):
        """Display one RPL_BANLIST (367) entry."""
        arguments = getattr(event, "arguments", None) or []
        if len(arguments) < 2:
            return
        channel, mask = arguments[0], arguments[1]
        setter = arguments[2] if len(arguments) > 2 else ""
        detail = f"ban: {mask}"
        if setter:
            detail += f" (set by {setter})"
        self._emit_channel_or_status(channel, detail, event, mark_unread=False)

    def on_endofbanlist(self, connection, event):
        """Display RPL_ENDOFBANLIST (368)."""
        arguments = getattr(event, "arguments", None) or []
        if not arguments:
            return
        channel = arguments[0]
        summary = arguments[1] if len(arguments) > 1 else "End of channel ban list"
        self._emit_channel_or_status(channel, summary, event, mark_unread=False)

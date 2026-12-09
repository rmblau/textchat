from textchat.utils.irc_message import client_nickname_keys
from textchat.utils.irc_message import extract_irc_nickname
from textchat.utils.irc_message import roster_has_topic_privilege
from textchat.utils.irc_message import split_status_prefixes


class ChannelAndRosterMixin:
    """Channel roster, mode, topic, invite, and presence tracking."""

    _STATUS_PREFIXES = {
        "q": "~",
        "a": "&",
        "o": "@",
        "O": "!",
        "h": "%",
        "v": "+",
    }
    _STATUS_PREFIX_ORDER = "~&@!%+"
    _TOPIC_PRIVILEGE_MODES = frozenset({"q", "a", "o", "O"})
    _MODES_WITH_ARGUMENT = frozenset("beIqahovO")
    _MODES_WITH_ARGUMENT_WHEN_SET = frozenset("kl")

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
        modes_by_user = self.channel_user_modes.get(channel_key)
        if modes_by_user is not None:
            modes_by_user.pop(nickname_key, None)
        self._publish_channel_users(channel)

    def has_topic_privilege(self, channel: str) -> bool:
        """Return True if the local user holds +o/+O (or +q/+a) in *channel*."""
        if not channel:
            return False
        candidate_keys = client_nickname_keys(self)
        if not candidate_keys:
            return False

        channel_key = self._channel_key(channel)
        modes_by_user = self.channel_user_modes.get(channel_key, {})
        if any(
            modes_by_user.get(nick_key, set()) & self._TOPIC_PRIVILEGE_MODES
            for nick_key in candidate_keys
        ):
            return True

        return roster_has_topic_privilege(
            self.channel_users.get(channel_key, set()), candidate_keys
        )

    def _update_user_status(self, channel, nickname, mode, adding):
        """Apply one channel privilege mode to the cached NAMES entry."""
        channel_key = self._channel_key(channel)
        users = self.channel_users.setdefault(channel_key, set())
        nickname_key = self._nickname_key(nickname)
        modes_by_user = self.channel_user_modes.setdefault(channel_key, {})
        active_modes = modes_by_user.setdefault(nickname_key, set())
        if adding:
            active_modes.add(mode)
        else:
            active_modes.discard(mode)

        existing = next(
            (user for user in users if self._nickname_key(user) == nickname_key),
            None,
        )
        base_nickname = extract_irc_nickname(existing or nickname)
        existing_prefixes, _ = split_status_prefixes(existing) if existing else ("", "")
        prefixes = set(existing_prefixes)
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

    def _handle_user_mode(self, event, *, is_snapshot: bool = False) -> None:
        """Track user mode flags and forward changes to the UI."""
        arguments = [arg for arg in (getattr(event, "arguments", None) or []) if arg]
        if is_snapshot and len(arguments) >= 2 and arguments[0][0] not in "+-":
            arguments = arguments[1:]
        if not arguments:
            return

        target = getattr(event, "target", None) or self.nickname
        modes = set() if is_snapshot else set(self.user_modes)
        adding = True
        for token in arguments:
            for ch in token:
                if ch == "+":
                    adding = True
                elif ch == "-":
                    adding = False
                elif ch.isalpha():
                    if adding:
                        modes.add(ch)
                    else:
                        modes.discard(ch)
        self.user_modes = modes

        source = getattr(event, "source", None)
        setter = source.nick if source and getattr(source, "nick", None) else "Server"
        details = " ".join(arguments)
        active_modes = "".join(sorted(self.user_modes))
        timestamp, _, _ = self._format_event_time(event)
        handler = getattr(self.app, "handle_user_mode", None)
        if callable(handler):
            handler(
                target,
                details,
                setter,
                active_modes,
                timestamp,
                is_snapshot=is_snapshot,
            )

    def on_umode(self, connection, event):
        """Handle IRC UMODE changes dispatched by python-irc for user targets."""
        self._handle_user_mode(event, is_snapshot=False)

    def on_umodeis(self, connection, event):
        """Handle numeric 221 (RPL_UMODEIS) user mode snapshots."""
        self._handle_user_mode(event, is_snapshot=True)

    def on_mode(self, connection, event):
        """Log channel/user MODE changes and keep privilege prefixes in sync."""
        channel = event.target
        if not channel or not event.arguments:
            return
        if channel[0] not in "#&!+":
            self._handle_user_mode(event, is_snapshot=False)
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
        timestamp, _, _ = self._format_event_time(event)
        self.app.handle_irc_message(
            timestamp,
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
            self.channel_user_modes[channel_key] = {}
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

    def _should_hide_membership_event(self) -> bool:
        """Return True when routine JOIN/PART/QUIT/NICK lines are suppressed."""
        settings = getattr(self.app, "chat_behavior_settings", None)
        if isinstance(settings, dict):
            return bool(settings.get("hide_join_part_quit", False))
        return False

    def on_join(self, connection, event):
        sender = event.source.nick

        try:
            message = event.arguments[0]
        except IndexError:
            message = "has joined"

        channel = event.target
        channel_key = self._channel_key(channel)
        timestamp, _, _ = self._format_event_time(event)
        classes = "italics"

        self.app.ensure_channel_tab(channel)

        self.channel_names[channel_key] = channel
        users = self.channel_users.setdefault(channel_key, set())
        sender_key = self._nickname_key(sender)
        if not any(self._nickname_key(member) == sender_key for member in users):
            users.add(sender)
        self._publish_channel_users(channel)

        if (
            self._nickname_key(self.nickname) != self._nickname_key(sender)
            and not self._should_hide_membership_event()
        ):
            self.app.handle_irc_message(
                timestamp,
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

        timestamp, _, _ = self._format_event_time(event)
        self._remove_user_from_channel(event.target, nickname)
        if not self._should_hide_membership_event():
            self.app.handle_irc_message(
                timestamp,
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
        is_ignored = getattr(self, "_is_event_ignored", None)
        if callable(is_ignored) and is_ignored(event):
            return

        inviter = event.source.nick if event.source else "Server"
        channel = event.arguments[0]
        self.app.handle_incoming_invite(channel, inviter)

    def on_nick(self, connection, event):
        old_nickname = event.source.nick
        new_nickname = event.target

        if not old_nickname or not new_nickname:
            return

        old_key = self._nickname_key(old_nickname)
        new_key = self._nickname_key(new_nickname)

        # Update locally stored nickname before publishing user-tree updates
        # so privilege checks see the new nickname immediately.
        if old_key == self._nickname_key(self.nickname):
            self.nickname = new_nickname

        for channel_key, users in tuple(self.channel_users.items()):
            renamed = set()
            changed = False

            for member in users:
                if self._nickname_key(member) == old_key:
                    prefixes, _ = split_status_prefixes(member)
                    renamed.add(prefixes + new_nickname)
                    changed = True
                else:
                    renamed.add(member)

            if not changed:
                continue

            self.channel_users[channel_key] = renamed
            modes_by_user = self.channel_user_modes.get(channel_key)
            if (
                modes_by_user is not None
                and old_key != new_key
                and old_key in modes_by_user
            ):
                modes_by_user[new_key] = modes_by_user.pop(old_key)
            channel = self.channel_names[channel_key]
            self._publish_channel_users(channel)

            timestamp, _, _ = self._format_event_time(event)
            if not self._should_hide_membership_event():
                self.app.handle_irc_message(
                    timestamp,
                    channel,
                    old_nickname,
                    f"is now known as {new_nickname}",
                    "italics",
                    mark_unread=False,
                )

        if old_key != new_key:
            if old_key in self.away_users:
                self.away_users[new_key] = self.away_users.pop(old_key)
            if old_key in self.user_accounts:
                self.user_accounts[new_key] = self.user_accounts.pop(old_key)

    def on_away(self, connection, event):
        """Handle IRCv3 ``away-notify`` AWAY status updates."""
        if not event.source or not event.source.nick:
            return
        nickname = event.source.nick
        nick_key = self._nickname_key(nickname)
        reason = event.arguments[0].strip() if event.arguments else ""
        if reason:
            self.away_users[nick_key] = reason
        else:
            self.away_users.pop(nick_key, None)

        handler = getattr(self.app, "handle_user_away", None)
        if callable(handler):
            timestamp, _, _ = self._format_event_time(event)
            handler(nickname, reason or None, timestamp)

    def on_account(self, connection, event):
        """Handle IRCv3 ``account-notify`` account login/logout events."""
        if not event.source or not event.source.nick:
            return
        nickname = event.source.nick
        nick_key = self._nickname_key(nickname)
        raw_account = (
            event.target
            if event.target is not None
            else (event.arguments[0] if event.arguments else "")
        )
        account = None if not raw_account or raw_account == "*" else raw_account
        if account is not None:
            self.user_accounts[nick_key] = account
        else:
            self.user_accounts.pop(nick_key, None)

        handler = getattr(self.app, "handle_user_account", None)
        if callable(handler):
            timestamp, _, _ = self._format_event_time(event)
            handler(nickname, account, timestamp)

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

        timestamp, _, _ = self._format_event_time(event)
        self._remove_user_from_channel(event.target, nickname)
        self.app.handle_irc_message(
            timestamp,
            event.target,
            nickname,
            message,
            "italics",
        )
        if self._nickname_key(nickname) == self._nickname_key(self.nickname):
            self.app.handle_local_kick(event.target, kicker, reason)

    def on_quit(self, connection, event):
        nickname = event.source.nick
        nick_key = self._nickname_key(nickname)
        if nick_key == self._nickname_key(self.nickname):
            return

        reason = event.arguments[0] if event.arguments else ""
        message = "has quit"
        if reason:
            message += f" — {reason}"

        timestamp, _, _ = self._format_event_time(event)
        for channel_key, channel in tuple(self.channel_names.items()):
            users = self.channel_users.get(channel_key, set())
            if not any(self._nickname_key(user) == nick_key for user in users):
                continue

            self._remove_user_from_channel(channel, nickname)
            if not self._should_hide_membership_event():
                self.app.handle_irc_message(
                    timestamp,
                    channel,
                    nickname,
                    message,
                    "italics",
                    mark_unread=False,
                )
        self.away_users.pop(nick_key, None)
        self.user_accounts.pop(nick_key, None)

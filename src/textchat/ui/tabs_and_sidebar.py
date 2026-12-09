import re

from textchat.screens.irc import IRCScreen
from textchat.screens.topic import TopicScreen
from textchat.utils.irc_message import client_nickname_keys
from textchat.utils.irc_message import is_channel_name
from textchat.utils.irc_message import mentions_highlight
from textchat.utils.irc_message import roster_has_topic_privilege
from textchat.utils.irc_message import sort_channel_users
from textchat.utils.irc_message import strip_status_prefixes
from textchat.utils.nickcomplete import NickCompletion
from textchat.widgets.channeltree import ChannelTree
from textchat.widgets.chatmessage import ChatMessage
from textchat.widgets.usertree import UserTree
from textual.css.query import NoMatches
from textual.widgets import Button
from textual.widgets import Label
from textual.widgets import Static
from textual.widgets import TabbedContent
from textual.widgets import TabPane
from textual.widgets._content_switcher import ContentSwitcher
from textual.widgets._tabbed_content import ContentTabs


class TabsAndSidebarMixin:
    """Tab management, unread badges, nick completion, topic UI, and sidebars."""

    def _ordered_tab_panes(
        self,
    ) -> tuple[TabbedContent, list[TabPane]] | tuple[None, list[TabPane]]:
        try:
            tabbed = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
            switcher = tabbed.get_child_by_type(ContentSwitcher)
        except NoMatches:
            return None, []
        panes = [pane for pane in switcher.children if isinstance(pane, TabPane)]
        return tabbed, panes

    def action_next_tab(self) -> None:
        """Switch to the next open conversation tab (wrapping around)."""
        self._step_active_tab(1)

    def action_previous_tab(self) -> None:
        """Switch to the previous open conversation tab (wrapping around)."""
        self._step_active_tab(-1)

    def _step_active_tab(self, offset: int) -> None:
        tabbed, panes = self._ordered_tab_panes()
        if tabbed is None or not panes:
            return
        active_pane = tabbed.active_pane
        if active_pane in panes:
            next_index = (panes.index(active_pane) + offset) % len(panes)
        else:
            next_index = 0
        target_id = panes[next_index].id
        if target_id:
            tabbed.active = target_id

    def action_switch_tab(self, number: int) -> None:
        """Switch directly to 1-based open tab *number*."""
        tabbed, panes = self._ordered_tab_panes()
        if tabbed is None or not 1 <= number <= len(panes):
            return
        target_id = panes[number - 1].id
        if target_id:
            tabbed.active = target_id

    def action_jump_to_unread(self) -> None:
        """Jump to the next unread tab, prioritizing highlights and PMs."""
        tabbed, panes = self._ordered_tab_panes()
        if tabbed is None or not panes:
            return
        active_pane = tabbed.active_pane
        start = (
            (panes.index(active_pane) + 1) % len(panes) if active_pane in panes else 0
        )
        ordered = panes[start:] + panes[:start]

        unread = getattr(self, "unread_tabs", set())
        notifications = getattr(self, "notification_counts", {})
        highlighted = [
            pane for pane in ordered if pane.id and notifications.get(pane.id, 0) > 0
        ]
        target = next(
            iter(highlighted),
            next((pane for pane in ordered if pane.id and pane.id in unread), None),
        )
        if target is not None and target.id:
            tabbed.active = target.id

    async def action_move_tab_left(self) -> None:
        await self._move_active_tab(-1)

    async def action_move_tab_right(self) -> None:
        await self._move_active_tab(1)

    async def _move_active_tab(self, direction: int) -> None:
        tabbed = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        active_pane = tabbed.active_pane
        if active_pane is None or active_pane.id is None:
            return

        switcher = tabbed.get_child_by_type(ContentSwitcher)
        panes = [pane for pane in switcher.children if isinstance(pane, TabPane)]
        index = panes.index(active_pane)
        destination = index + direction

        if not 0 <= destination < len(panes):
            return

        neighbor = panes[destination]
        tabs = tabbed.get_child_by_type(ContentTabs)
        tab_list = tabs.query_one("#tabs-list")

        active_tab = tabbed.get_tab(active_pane)
        neighbor_tab = tabbed.get_tab(neighbor)

        if direction < 0:
            tab_list.move_child(active_tab, before=neighbor_tab)
            switcher.move_child(active_pane, before=neighbor)
        else:
            tab_list.move_child(active_tab, after=neighbor_tab)
            switcher.move_child(active_pane, after=neighbor)

        tabbed.active = active_pane.id

    @staticmethod
    def _channel_pane_id(channel):
        return channel.replace("#", "").lower()

    @staticmethod
    def _channel_key(channel):
        """Return the case-insensitive key used for IRC channel state."""
        return channel.casefold()

    @staticmethod
    def _private_pane_id(nickname):
        """Return the case-insensitive tab ID used for direct messages."""
        return strip_status_prefixes(nickname).casefold()

    async def _ensure_server_status_tab(self) -> TabPane | None:
        """Create the dedicated server status tab if it is not open yet."""
        try:
            tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        except NoMatches:
            return None

        try:
            return tabbed_content.get_pane(self.SERVER_STATUS_TAB_ID)
        except NoMatches:
            await tabbed_content.add_pane(
                TabPane(
                    self._tab_title(self.SERVER_STATUS_TAB_NAME),
                    Label(),
                    name=self.SERVER_STATUS_TAB_NAME,
                    id=self.SERVER_STATUS_TAB_ID,
                )
            )
            return tabbed_content.get_pane(self.SERVER_STATUS_TAB_ID)

    def _backfill_channel_log(self, pane: TabPane, channel: str) -> None:
        """Optionally load recent saved log lines into a newly opened channel tab."""
        behavior = getattr(self, "chat_behavior_settings", None) or {}
        try:
            limit = int(behavior.get("log_backfill_lines", 0))
        except (TypeError, ValueError):
            limit = 0
        if limit <= 0:
            return
        logger = getattr(self, "chat_logger", None)
        if logger is None:
            return
        network = getattr(self, "active_network_name", None) or "default"
        lines = logger.read_recent_lines(network, channel, limit=limit)
        if not lines:
            return
        for line in lines:
            pane.mount(self._message_label(line, classes="italics"))
        self._trim_scrollback(pane)

    async def _ensure_channel_tab(self, channel):
        """Create a tab when local settings or ZNC expose a channel."""
        channel = channel.strip()
        if not channel:
            return

        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        pane_id = self._channel_pane_id(channel)

        try:
            tabbed_content.get_pane(pane_id)
        except Exception:
            await tabbed_content.add_pane(
                TabPane(self._tab_title(channel), Label(), name=channel, id=pane_id)
            )
            pane = tabbed_content.get_pane(pane_id)
            self._backfill_channel_log(pane, channel)

    async def ensure_private_tab(
        self, nickname: str, *, activate: bool = True
    ) -> TabPane | None:
        """Open or reuse a private-message tab for *nickname*."""
        clean_nick = strip_status_prefixes(nickname)
        if not clean_nick:
            return None
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        pane_id = self._private_pane_id(clean_nick)
        try:
            pane = tabbed_content.get_pane(pane_id)
        except NoMatches:
            await tabbed_content.add_pane(
                TabPane(
                    self._tab_title(clean_nick),
                    Label(),
                    name=clean_nick,
                    id=pane_id,
                )
            )
            pane = tabbed_content.get_pane(pane_id)
        if activate:
            tabbed_content.active = pane_id
        return pane

    def _known_channels(self) -> set[str]:
        """Collect all joined, cached, and open channel names."""
        known: set[str] = set()
        client = getattr(self, "irc_client", None)
        for name in getattr(client, "channels", ()) or ():
            if is_channel_name(name):
                known.add(name)
        for name in (getattr(client, "channel_names", {}) or {}).values():
            if is_channel_name(name):
                known.add(name)
        _, panes = self._ordered_tab_panes()
        for pane in panes:
            if is_channel_name(pane.name):
                known.add(pane.name)
        return known

    def _completion_candidates(
        self, token: str, match_start: int, channel_key: str
    ) -> tuple[list[str], str]:
        """Return matching ``(candidates, suffix)`` for /commands, #channels, or nicks."""
        if token.startswith("/") and match_start == 0:
            needle = token.casefold()
            commands = sorted(
                {
                    cmd
                    for cmd in getattr(self, "action_list", ())
                    if cmd.casefold().startswith(needle)
                },
                key=str.casefold,
            )
            return commands, " "

        if is_channel_name(token):
            needle = token.casefold()
            channels = sorted(
                {
                    ch
                    for ch in self._known_channels()
                    if ch.casefold().startswith(needle)
                },
                key=str.casefold,
            )
            return channels, (" " if match_start == 0 else "")

        prefix = strip_status_prefixes(token).casefold()
        users = self.channel_users.get(channel_key, set())
        nicks = sorted(
            {
                strip_status_prefixes(user)
                for user in users
                if strip_status_prefixes(user).casefold().startswith(prefix)
            },
            key=str.casefold,
        )
        return nicks, (": " if match_start == 0 else "")

    def complete_nickname(self, chat_input):
        active_pane = self.get_screen("irc").query_one(TabbedContent).active_pane
        if active_pane is None:
            return False

        channel = active_pane.name.casefold()
        state = getattr(chat_input, "nick_completion", None)

        if (
            state
            and state.channel == channel
            and chat_input.value == state.rendered_value
            and chat_input.cursor_position == state.cursor_position
        ):
            state.index = (state.index + 1) % len(state.candidates)
            nickname = state.candidates[state.index]
            replacement = nickname + state.suffix

            chat_input.value = state.before + replacement + state.after
            chat_input.cursor_position = len(state.before) + len(replacement)
            state.rendered_value = chat_input.value
            state.cursor_position = chat_input.cursor_position
            return True

        before_cursor = chat_input.value[: chat_input.cursor_position]
        match = re.search(r"(\S+)$", before_cursor)
        if match is None:
            return False

        before = before_cursor[: match.start()]
        after = chat_input.value[chat_input.cursor_position :]
        candidates, suffix = self._completion_candidates(
            match.group(1), match.start(), channel
        )

        if not candidates:
            return False

        nickname = candidates[0]
        replacement = nickname + suffix

        chat_input.value = before + replacement + after
        chat_input.cursor_position = len(before) + len(replacement)
        chat_input.nick_completion = NickCompletion(
            channel=channel,
            before=before,
            after=after,
            candidates=candidates,
            index=0,
            suffix=suffix,
            rendered_value=chat_input.value,
            cursor_position=chat_input.cursor_position,
        )
        return True

    @staticmethod
    def _scroll_tab_to_end(tabbed_content: TabbedContent, pane: TabPane) -> None:
        """Scroll the chat view to the bottom if *pane* is still active."""
        if tabbed_content.active_pane is pane:
            tabbed_content.scroll_end(animate=False, force=True)

    def _log_message(self, pane: TabPane, message_label: ChatMessage) -> None:
        """Write a rendered message line to the active target's chat log."""
        logger = getattr(self, "chat_logger", None)
        if logger is None or not pane.name:
            return
        network = getattr(self, "active_network_name", None) or "default"
        logger.log_message(network, pane.name, str(message_label.content))

    def _trim_scrollback(self, pane: TabPane) -> None:
        """Prune the oldest ChatMessage widgets beyond MAX_SCROLLBACK_MESSAGES."""
        cap = getattr(self, "MAX_SCROLLBACK_MESSAGES", 1000)
        if cap <= 0:
            return
        messages = [
            child
            for child in pane.children
            if isinstance(child, ChatMessage)
            and not getattr(child, "_scrollback_pruned", False)
        ]
        excess = len(messages) - cap
        if excess <= 0:
            return

        pruned = messages[:excess]
        for old_widget in pruned:
            old_widget._scrollback_pruned = True
            old_widget.remove()

        prune_search = getattr(self, "_prune_search_matches", None)
        if callable(prune_search):
            prune_search(pruned)

    def _append_message(self, pane, message_label, *, scroll_to_end: bool = False):
        """Mount a message, enforce scrollback cap, and optionally scroll down."""
        pane.mount(message_label)
        self._trim_scrollback(pane)
        self._log_message(pane, message_label)
        if not scroll_to_end:
            return

        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        if tabbed_content.active_pane is pane:
            message_label.call_after_refresh(
                self._scroll_tab_to_end,
                tabbed_content,
                pane,
            )

    def _tab_title(self, name: str) -> str:
        """Return a tab's base title, parenthesized while disconnected."""
        return f"({name})" if getattr(self, "connection_lost", False) else name

    def _format_tab_label(self, pane: TabPane) -> str:
        """Build a tab's full label with connection status and unread counters."""
        base = self._tab_title(pane.name or "")
        unread_count = self.unread_counts.get(pane.id, 0)
        notification_count = self.notification_counts.get(pane.id, 0)
        label = base
        if unread_count:
            label += f" ({unread_count})"
        if notification_count:
            label += f"(*{notification_count})"
        return label

    def _refresh_all_tab_labels(self) -> None:
        """Sync every open tab's label with the current connection state."""
        try:
            tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
            switcher = tabbed_content.get_child_by_type(ContentSwitcher)
        except NoMatches:
            return

        for pane in switcher.children:
            if not isinstance(pane, TabPane) or pane.name is None:
                continue
            try:
                tab = tabbed_content.get_tab(pane)
            except NoMatches:
                continue
            label = self._format_tab_label(pane)
            if tab.label_text != label:
                tab.label = label

    def _set_tab_unread(self, pane, unread: bool, notification: bool = False) -> None:
        """Update an inactive tab's message and notification counters."""
        if pane.id is None or pane.name is None:
            return

        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        try:
            tab = tabbed_content.get_tab(pane)
        except NoMatches:
            return

        if unread:
            self.unread_tabs.add(pane.id)
            self.unread_counts[pane.id] = self.unread_counts.get(pane.id, 0) + 1
            if notification:
                self.notification_counts[pane.id] = (
                    self.notification_counts.get(pane.id, 0) + 1
                )
        else:
            self.unread_tabs.discard(pane.id)
            self.unread_counts.pop(pane.id, None)
            self.notification_counts.pop(pane.id, None)

        label = self._format_tab_label(pane)
        if tab.label_text != label:
            tab.label = label

    def _clear_unread_marker(self, pane: TabPane | None) -> None:
        """Remove any transient read-marker divider inside *pane*."""
        if pane is None:
            return
        for marker in list(pane.query(".unread-marker")):
            marker.remove()

    def _ensure_unread_marker(self, pane: TabPane, before_widget=None) -> None:
        """Insert a single transient unread divider before the first unread line."""
        if list(pane.query(".unread-marker")):
            return
        marker = Static(
            "─── New messages ───",
            classes="unread-marker",
            markup=False,
        )
        if before_widget is not None and before_widget.parent is pane:
            pane.mount(marker, before=before_widget)
        else:
            pane.mount(marker)

    def _mark_tab_unread_if_inactive(
        self,
        pane,
        notification: bool = False,
        *,
        before_widget=None,
    ) -> None:
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        if tabbed_content.active_pane is not pane:
            self._ensure_unread_marker(pane, before_widget=before_widget)
            self._set_tab_unread(pane, True, notification=notification)

    def can_edit_topic(self, channel: str | None) -> bool:
        """Return True if the local user has +o/+O (or +q/+a) in *channel*."""
        if not channel or channel[0] not in "#&!+":
            return False
        if getattr(self, "connection_lost", False):
            return False
        client = getattr(self, "irc_client", None)
        if client is None:
            return False

        has_priv = getattr(client, "has_topic_privilege", None)
        if callable(has_priv) and has_priv(channel):
            return True

        candidate_keys = client_nickname_keys(client)
        if not candidate_keys:
            return False

        return roster_has_topic_privilege(
            self.channel_users.get(self._channel_key(channel), set()),
            candidate_keys,
        )

    def _refresh_active_topic_bar(self) -> None:
        """Refresh the topic bar and edit button for the currently active tab."""
        try:
            active_pane = (
                self.get_screen("irc", IRCScreen).query_one(TabbedContent).active_pane
            )
        except NoMatches:
            return
        self.update_topic_bar(active_pane.name if active_pane is not None else None)

    def update_topic_bar(self, channel: str | None) -> None:
        """Render the active channel's cached IRC topic and edit control."""
        try:
            irc_screen = self.get_screen("irc", IRCScreen)
            topic_bar = irc_screen.query_one("#topic-bar", Static)
        except NoMatches:
            return

        try:
            edit_button = irc_screen.query_one("#edit-topic-button", Button)
        except NoMatches:
            edit_button = None

        if not channel or channel[0] not in "#&!+":
            topic_bar.update("No channel selected")
            if edit_button is not None:
                edit_button.remove_class("visible")
                edit_button.disabled = True
            return

        topic = self.channel_topics.get(channel.casefold(), "")
        topic_bar.update(f"({channel}) {topic or 'No topic set'}")
        if edit_button is not None:
            can_edit = self.can_edit_topic(channel)
            edit_button.disabled = not can_edit
            edit_button.set_class(can_edit, "visible")

    def open_topic_editor(self, channel: str) -> None:
        """Present the TopicScreen editor for *channel* if the user has +o or +O."""
        if not self.can_edit_topic(channel):
            self.notify(
                f"Cannot edit topic in {channel}: +o or +O required.",
                severity="warning",
            )
            return

        current_topic = self.channel_topics.get(channel.casefold(), "")

        def apply_topic(new_topic: str | None) -> None:
            if new_topic is None:
                return
            if not self.can_edit_topic(channel):
                self.notify(
                    f"Cannot edit topic in {channel}: +o or +O required.",
                    severity="warning",
                )
                return
            self._run_connection_command(
                lambda: self.irc_client.set_topic(channel, new_topic)
            )

        self.push_screen(TopicScreen(channel, current_topic), apply_topic)

    async def action_close_current_tab(self) -> None:
        """Hide the active tab without parting the ZNC channel."""
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        active_pane = tabbed_content.active_pane
        if (
            active_pane is None
            or not active_pane.name
            or active_pane.id == self.SERVER_STATUS_TAB_ID
        ):
            return
        self.tab_drafts.pop(active_pane.id, None)
        await self._close_channel_tab(active_pane.name)

    async def _close_channel_tab(self, channel) -> None:
        """Remove one tab without sending an IRC PART command."""
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        pane_id = self._channel_pane_id(channel)
        try:
            pane = tabbed_content.get_pane(pane_id)
        except NoMatches:
            return
        if pane.id is not None:
            self.unread_tabs.discard(pane.id)
            self.unread_counts.pop(pane.id, None)
            self.notification_counts.pop(pane.id, None)
        await tabbed_content.remove_pane(pane_id)

    def irc_message(
        self,
        time,
        channel,
        sender,
        message,
        classes,
        mark_unread=True,
        scroll_to_end=False,
        allow_highlight=True,
    ):
        self.tab = (
            self.get_screen("irc", IRCScreen)
            .query_one(TabbedContent)
            .get_pane(channel.replace("#", "").lower())
        )

        highlight_words = (getattr(self, "notification_settings", None) or {}).get(
            "highlight_words", ()
        )
        notification = allow_highlight and mentions_highlight(
            self.irc_client.nickname, message, highlight_words
        )
        if notification:
            self._notify_tab(
                self.tab.id,
                f"{time} <{sender}> {message}",
                title=channel,
            )

        label = self._message_label(
            f"{time} <{sender}> {message}",
            classes="highlight" if notification else classes,
        )
        self._append_message(
            self.tab,
            label,
            scroll_to_end=scroll_to_end or notification,
        )

        if mark_unread:
            self._mark_tab_unread_if_inactive(
                self.tab, notification=notification, before_widget=label
            )

    async def received_private_message(
        self,
        time,
        sender,
        message,
        classes,
        *,
        tab_target=None,
        is_self=False,
        scroll_to_end=False,
    ):
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        tab_name = tab_target or sender
        self.tab = await self.ensure_private_tab(tab_name, activate=False)
        if self.tab is None:
            return

        label = self._message_label(
            f"{time} <{sender}> {message}",
            classes=classes,
        )
        self._append_message(
            self.tab,
            label,
            scroll_to_end=scroll_to_end,
        )
        if not is_self:
            if tabbed_content.active_pane != self.tab:
                self._notify_tab(
                    self.tab.id,
                    f"<{sender}> {message}",
                    title="Private Message",
                )
            self._mark_tab_unread_if_inactive(
                self.tab, notification=True, before_widget=label
            )

    def irc_action(
        self,
        time,
        channel,
        sender,
        action,
        *,
        mark_unread=True,
        scroll_to_end=False,
        allow_highlight=True,
    ):
        """Render a CTCP ACTION received in a channel."""
        self.tab = (
            self.get_screen("irc", IRCScreen)
            .query_one(TabbedContent)
            .get_pane(channel.replace("#", "").lower())
        )
        highlight_words = (getattr(self, "notification_settings", None) or {}).get(
            "highlight_words", ()
        )
        notification = allow_highlight and mentions_highlight(
            self.irc_client.nickname, action, highlight_words
        )
        line = f"{time} * {sender} {action}"
        if notification:
            self._notify_tab(self.tab.id, line, title=channel)

        label = self._message_label(
            line,
            classes="highlight" if notification else "italics",
        )
        self._append_message(
            self.tab,
            label,
            scroll_to_end=scroll_to_end or notification,
        )
        if mark_unread:
            self._mark_tab_unread_if_inactive(
                self.tab, notification=notification, before_widget=label
            )

    async def received_private_action(
        self,
        time,
        sender,
        action,
        *,
        tab_target=None,
        is_self=False,
        scroll_to_end=False,
    ):
        """Render a CTCP ACTION received in a private-message tab."""
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        line = f"{time} * {sender} {action}"
        tab_name = tab_target or sender
        self.tab = await self.ensure_private_tab(tab_name, activate=False)
        if self.tab is None:
            return

        label = self._message_label(line, classes="italics")
        self._append_message(
            self.tab,
            label,
            scroll_to_end=scroll_to_end,
        )
        if not is_self:
            if tabbed_content.active_pane != self.tab:
                self._notify_tab(self.tab.id, line, title="Private Message")
            self._mark_tab_unread_if_inactive(
                self.tab, notification=True, before_widget=label
            )

    def add_to_tree(self, channel, user_list):
        """Update one channel entry and refresh its roster if it is selected."""
        tree = self.get_screen("irc", IRCScreen).query_one(ChannelTree)
        channel_key = self._channel_key(channel)
        self.channel_users[channel_key] = set(user_list)

        channel_node = self.node_list.get(channel_key)
        if channel_node is None:
            channel_node = tree.root.add_leaf(
                channel,
                data={"id": channel, "kind": "channel"},
            )
            self.node_list[channel_key] = channel_node
            self.channel_list = channel_node

        if self.selected_sidebar_channel == channel_key:
            self._render_user_sidebar(channel)

        try:
            active_pane = (
                self.get_screen("irc", IRCScreen).query_one(TabbedContent).active_pane
            )
        except NoMatches:
            active_pane = None
        if (
            active_pane is not None
            and active_pane.name is not None
            and active_pane.name.casefold() == channel.casefold()
        ):
            self.update_topic_bar(active_pane.name)

    def select_sidebar_channel(self, channel, *, activate_tab=True):
        """Show a channel's members and optionally switch to its chat tab."""
        channel_key = self._channel_key(channel)
        self.selected_sidebar_channel = channel_key
        self._render_user_sidebar(channel)

        if activate_tab:
            self.open_channel_tab(channel)

    def _render_user_sidebar(self, channel):
        """Render only the users belonging to the selected channel."""
        tree = self.get_screen("irc", IRCScreen).query_one(UserTree)
        users = self.channel_users.get(self._channel_key(channel), set())

        tree.reset(f"Users · {channel}")
        away_users = getattr(self, "away_users", {})
        group_by_role = bool(getattr(self, "sort_users_by_role", False))
        for user in sort_channel_users(users, group_by_role=group_by_role):
            nick_key = strip_status_prefixes(user).casefold()
            label = f"{user} (away)" if nick_key in away_users else user
            tree.root.add_leaf(label, data={"id": user, "kind": "user"})
        tree.root.expand()

    def _clear_user_sidebar(self):
        """Clear the roster when the active chat is not an IRC channel."""
        tree = self.get_screen("irc", IRCScreen).query_one(UserTree)
        tree.reset("Users")
        tree.root.expand()

    def remove_from_tree(self, channel):
        channel_key = self._channel_key(channel)
        node = self.node_list.pop(channel_key, None)
        if node is not None:
            node.remove()
        self.channel_users.pop(channel_key, None)
        self.channel_topics.pop(channel_key, None)
        if self.selected_sidebar_channel == channel_key:
            self.selected_sidebar_channel = None
            self._clear_user_sidebar()

    def _append_pm_status_if_open(self, nickname: str, line: str) -> None:
        """Log a subtle status change in an open PM tab for *nickname*, if any."""
        try:
            tabbed = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
            pane = tabbed.get_pane(self._private_pane_id(nickname))
        except NoMatches:
            return
        self._append_message(pane, self._message_label(line, classes="italics"))

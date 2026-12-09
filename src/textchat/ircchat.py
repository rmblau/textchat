import asyncio
import sys
import threading
from collections import deque
from datetime import datetime
from pathlib import Path

from irc.client import ServerNotConnectedError
from textchat.client import IRCApp  # noqa: F401 - kept for test monkeypatching
from textchat.client import WhoisInfo
from textchat.commands.dispatcher import SlashCommandMixin
from textchat.db.base import create_table
from textchat.db.db import ChannelOperations
from textchat.notifications import request_desktop_notification_permission
from textchat.notifications import send_desktop_notification
from textchat.screens.channel_list import ChannelListScreen
from textchat.screens.invited import InvitedScreen
from textchat.screens.irc import IRCScreen
from textchat.screens.kicked import KickedScreen
from textchat.screens.quit import QuitScreen
from textchat.screens.settings import SettingsScreen
from textchat.screens.whois import WhoisScreen
from textchat.ui.connection import ConnectionLifecycleMixin
from textchat.ui.search import ChannelSearchMixin
from textchat.ui.tabs_and_sidebar import TabsAndSidebarMixin
from textchat.utils.channels import load_channels  # noqa: F401 - kept for patching
from textchat.utils.chatlog import ChatLogger
from textchat.utils.clipboard import copy_to_system_clipboard
from textchat.utils.clipboard import read_from_system_clipboard
from textchat.utils.irc_formatting import MessageFormattingMixin
from textchat.utils.irc_message import strip_status_prefixes
from textchat.widgets.channeltree import ChannelTree
from textchat.widgets.input import ChatInput
from textchat.widgets.usertree import UserTree
from textual import on
from textual import work
from textual.app import App
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.widgets import Button
from textual.widgets import Input
from textual.widgets import TabbedContent
from textual.widgets import TabPane
from textual.widgets._content_switcher import ContentSwitcher
from textual.worker import get_current_worker


class TextChat(
    MessageFormattingMixin,
    TabsAndSidebarMixin,
    SlashCommandMixin,
    ChannelSearchMixin,
    ConnectionLifecycleMixin,
    App,
):
    """Main Textual IRC application composed from modular UI and IRC mixins."""

    # Resolve beside this module so running from the repository and from an
    # installed package use the same responsive stylesheet.
    CSS_PATH = Path(__file__).with_name("irc.tcss")
    SERVER_STATUS_TAB_ID = "server-status"
    SERVER_STATUS_TAB_NAME = "Status"
    DEFAULT_SCROLLBACK_MESSAGES = 1000
    MAX_SCROLLBACK_MESSAGES = DEFAULT_SCROLLBACK_MESSAGES
    SCREENS = {
        "irc": IRCScreen,
        "settings": SettingsScreen,
    }
    BINDINGS = [
        ("ctrl+h", "return_home", "Home"),
        ("ctrl+s", "open_settings", "Settings"),
        ("ctrl+w", "close_current_tab", "Close tab"),
        Binding("ctrl+q", "request_quit", "Quit", priority=True),
        ("ctrl+shift+left", "move_tab_left", "Move tab left"),
        ("ctrl+shift+right", "move_tab_right", "Move tab right"),
        Binding("ctrl+tab", "next_tab", "Next tab", show=False),
        Binding("ctrl+shift+tab", "previous_tab", "Previous tab", show=False),
        Binding("ctrl+pagedown", "next_tab", "Next tab", show=False),
        Binding("ctrl+pageup", "previous_tab", "Previous tab", show=False),
        Binding("alt+right", "next_tab", "Next tab", show=False),
        Binding("alt+left", "previous_tab", "Previous tab", show=False),
        Binding("alt+u", "jump_to_unread", "Unread tab"),
        *(
            Binding(f"alt+{index}", f"switch_tab({index})", f"Tab {index}", show=False)
            for index in range(1, 10)
        ),
        Binding("ctrl+f", "open_search", "Search", priority=True),
        Binding("escape", "close_search", "Close search", show=False),
        Binding("ctrl+shift+c", "screen.copy_text", "Copy selected text", show=False),
    ]
    MODES = {
        "irc": IRCScreen,
        "settings": SettingsScreen,
        "quit": QuitScreen,
    }

    @property
    def clipboard(self) -> str:
        """Return the OS clipboard when available, or Textual's local buffer."""
        system_clipboard = read_from_system_clipboard()
        if system_clipboard is not None:
            return system_clipboard
        return self._clipboard

    def copy_to_clipboard(self, text: str) -> None:
        """Copy text to Textual's local clipboard, OSC 52, and the OS clipboard."""
        super().copy_to_clipboard(text)
        copy_to_system_clipboard(text)

    async def _load_setting_or_default(self, attr: str, loader, default) -> None:
        if hasattr(self, attr):
            return
        try:
            setattr(self, attr, await loader())
        except Exception:
            setattr(self, attr, default)

    async def on_mount(self) -> None:
        await create_table()
        self.request_macos_notification_permission()
        self.channel_ops = ChannelOperations()
        self.spellcheck_settings = await self.channel_ops.get_spellcheck_settings()
        self.sidebar_color = await self.channel_ops.get_sidebar_color()
        await self._load_setting_or_default(
            "sort_users_by_role", self.channel_ops.get_sort_users_by_role, False
        )
        await self._load_setting_or_default(
            "ignore_masks", self.channel_ops.get_ignore_list, []
        )
        await self._load_setting_or_default(
            "spellcheck_dictionary", self.channel_ops.get_spellcheck_dictionary, []
        )
        await self._load_setting_or_default(
            "notification_settings",
            self.channel_ops.get_notification_settings,
            {
                "desktop_enabled": True,
                "bell_enabled": False,
                "highlight_words": [],
            },
        )
        await self._load_setting_or_default(
            "chat_behavior_settings",
            self.channel_ops.get_chat_behavior_settings,
            {
                "hide_join_part_quit": False,
                "timestamp_format": "%H:%M",
                "log_backfill_lines": 0,
            },
        )
        self.logging_settings = await self.channel_ops.get_logging_settings()
        if self.MAX_SCROLLBACK_MESSAGES == self.DEFAULT_SCROLLBACK_MESSAGES:
            try:
                self.MAX_SCROLLBACK_MESSAGES = (
                    await self.channel_ops.get_scrollback_limit()
                )
            except Exception:
                self.MAX_SCROLLBACK_MESSAGES = self.DEFAULT_SCROLLBACK_MESSAGES
        self.chat_logger = ChatLogger(
            enabled=self.logging_settings["enabled"],
            directory=self.logging_settings["directory"],
        )
        self.active_network_name = "default"

        self.channel_list = None
        # IRC prefixes are per-channel: keep roster structures channel-scoped.
        self.channel_users = {}
        self.channel_topics = {}
        self.away_users = {}
        self.user_accounts = {}
        self.node_list = {}
        self.selected_sidebar_channel = None
        self.tab_drafts = {}
        self.unread_tabs = set()
        self.unread_counts = {}
        self.notification_counts = {}
        self.active_server_id = None
        self._last_active_pane_id = None
        self.connection_lost = False
        self._reconnecting = False
        self._reconnect_pending = False
        self._search_matches = []
        self._search_index = -1
        self.action_list = [command for command, _ in self.COMMAND_HELP]
        self.irc_screen = self.get_screen("irc", IRCScreen)
        self.apply_sidebar_color()

        servers = await self.channel_ops.get_servers()
        if not servers:
            self.switch_mode("settings")
            return

        await self.show_network_picker()

    async def add_spellcheck_word(self, word: str) -> list[str]:
        """Add *word* to the persistent personal spell check dictionary."""
        clean = word.strip()
        current = list(getattr(self, "spellcheck_dictionary", []) or [])
        if not clean:
            return current
        if any(item.casefold() == clean.casefold() for item in current):
            return current
        current.append(clean)
        ops = getattr(self, "channel_ops", None)
        if ops is not None and hasattr(ops, "save_spellcheck_dictionary"):
            try:
                saved = await ops.save_spellcheck_dictionary(current)
                self.spellcheck_dictionary = saved
                return saved
            except Exception:
                pass
        self.spellcheck_dictionary = current
        return current

    def apply_sidebar_color(self):
        """Apply the saved color to both live sidebar trees."""
        try:
            irc_screen = self.get_screen("irc", IRCScreen)
            for tree_type in (ChannelTree, UserTree):
                irc_screen.query_one(tree_type).styles.color = self.sidebar_color
        except NoMatches:
            # The settings screen can be displayed before the IRC screen mounts.
            pass

    def apply_user_list_sorting(self) -> None:
        """Re-render the visible channel user roster using the updated sort mode."""
        selected = getattr(self, "selected_sidebar_channel", None)
        if not selected:
            return
        channel = selected
        node = getattr(self, "node_list", {}).get(selected)
        if node is not None and isinstance(node.data, dict):
            channel = node.data.get("id", channel)
        try:
            self._render_user_sidebar(channel)
        except NoMatches:
            pass

    def apply_logging_settings(self) -> None:
        """Apply updated chat logging settings to the live ChatLogger."""
        logger = getattr(self, "chat_logger", None)
        settings = getattr(self, "logging_settings", None)
        if logger is None or settings is None:
            return
        logger.configure(
            enabled=settings["enabled"],
            directory=settings["directory"],
        )

    def apply_scrollback_limit(self) -> None:
        """Immediately prune any open tabs exceeding the updated scrollback cap."""
        try:
            tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
            switcher = tabbed_content.get_child_by_type(ContentSwitcher)
        except NoMatches:
            return

        for pane in switcher.children:
            if isinstance(pane, TabPane):
                self._trim_scrollback(pane)

    def get_channel_list(self):
        if self.channel_list is None:
            return None
        return self.channel_list

    def format_timestamp(self, dt: datetime | None = None) -> str:
        """Format *dt* (or now) according to the configured timestamp format."""
        target = dt or datetime.now()
        fmt = getattr(self, "chat_behavior_settings", {}).get(
            "timestamp_format", "%H:%M"
        )
        try:
            rendered = target.strftime(fmt)
            if fmt == "%H:%M":
                return f"{target.hour}:{target.minute:02d}"
            return rendered
        except Exception:
            return f"{target.hour}:{target.minute:02d}"

    def _activate_tab_from_notification(self, tab_id: str) -> None:
        """Switch to *tab_id* on the installed IRC screen without resetting tabs."""
        try:
            irc_screen = self.get_screen("irc", IRCScreen)
            tabbed = irc_screen.query_one(TabbedContent)
            tabbed.get_pane(tab_id)
        except (NoMatches, KeyError):
            return

        if irc_screen in self.screen_stack:
            while self.screen is not irc_screen and len(self.screen_stack) > 1:
                self.pop_screen()
        elif self.screen is not irc_screen:
            self.push_screen("irc")

        tabbed.active = tab_id
        try:
            irc_screen.query_one(ChatInput).focus()
        except NoMatches:
            pass

    def _handle_notification_click(self, tab_id: str | None) -> None:
        """Route a desktop notification click back onto Textual's UI loop."""
        if not tab_id:
            return
        if threading.get_ident() == getattr(self, "_thread_id", None):
            self.call_later(self._activate_tab_from_notification, tab_id)
        else:
            self.call_from_thread(self._activate_tab_from_notification, tab_id)

    def _notify_tab(
        self,
        tab_id: str | None,
        message: str,
        title: str,
    ) -> None:
        """Record target *tab_id* and delegate to ``_notify(message, title)``."""
        self._next_notify_tab_id = tab_id
        try:
            self._notify(message, title=title)
        finally:
            self._next_notify_tab_id = None

    def _notify(self, message: str, title: str) -> None:
        """Show Textual's notice plus optional terminal bell and desktop alert."""
        self.notify(message, title=title)
        settings = getattr(self, "notification_settings", None) or {}
        if settings.get("bell_enabled", False):
            bell = getattr(self, "bell", None)
            if callable(bell):
                bell()
        if settings.get("desktop_enabled", True):
            pending = getattr(self, "_pending_notification_tabs", None)
            if pending is None:
                pending = deque(maxlen=32)
                self._pending_notification_tabs = pending
            pending.append(getattr(self, "_next_notify_tab_id", None))
            self.send_macos_notification(title, message)

    @on(ChatInput.Changed, "#chat-input")
    def save_active_tab_draft(self, event: ChatInput.Changed) -> None:
        """Keep the current input text with its active channel or PM tab."""
        if not isinstance(event.input, ChatInput):
            return
        try:
            tabbed = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        except (NoMatches, KeyError):
            return
        pane = tabbed.active_pane
        if pane is not None and pane.id is not None:
            self.tab_drafts[pane.id] = event.value

    @on(ChatInput.Submitted, "#chat-input")
    async def send_message(self, event) -> None:
        await self._handle_input_submission(event)

    @on(Button.Pressed, "#edit-topic-button")
    async def handle_edit_topic_button(self, event: Button.Pressed) -> None:
        """Open the modal topic editor for the active channel when permitted."""
        try:
            active_pane = (
                self.get_screen("irc", IRCScreen).query_one(TabbedContent).active_pane
            )
        except NoMatches:
            return
        channel = active_pane.name if active_pane is not None else None
        if not self.can_edit_topic(channel):
            self.notify(
                "Channel operator (+o or +O) privileges required to edit the topic.",
                severity="warning",
            )
            return
        self.open_topic_editor(channel)

    @on(TabbedContent.TabActivated)
    def clear_active_tab_unread(self, event: TabbedContent.TabActivated) -> None:
        """Read a tab as soon as the user switches to it."""
        prev_id = getattr(self, "_last_active_pane_id", None)
        if prev_id and prev_id != event.pane.id:
            try:
                previous_pane = event.tabbed_content.get_pane(prev_id)
            except NoMatches:
                previous_pane = None
            self._clear_unread_marker(previous_pane)
        self._last_active_pane_id = event.pane.id

        self._set_tab_unread(event.pane, False)
        self.update_topic_bar(event.pane.name)
        if event.pane.name and event.pane.name[0] in "#&!+":
            self.select_sidebar_channel(event.pane.name, activate_tab=False)
        else:
            self.selected_sidebar_channel = None
            self._clear_user_sidebar()
        chat_input = self.get_screen("irc", IRCScreen).query_one(ChatInput)
        draft = self.tab_drafts.get(event.pane.id, "")
        chat_input.reset_history_navigation()
        chat_input.value = draft
        chat_input.cursor_position = len(draft)
        chat_input.nick_completion = None
        if self._is_search_open():
            search_input = self.get_screen("irc", IRCScreen).query_one(
                "#search-input", Input
            )
            self._run_channel_search(search_input.value, jump_to_latest=True)
            return
        self.call_after_refresh(
            event.tabbed_content.scroll_end,
            animate=False,
            force=True,
        )

    @on(Input.Changed, "#search-input")
    def handle_search_query_changed(self, event: Input.Changed) -> None:
        if self._is_search_open():
            self._run_channel_search(event.value, jump_to_latest=True)

    @on(Input.Submitted, "#search-input")
    def handle_search_submitted(self, event: Input.Submitted) -> None:
        self._step_channel_search(1)

    @on(Button.Pressed, "#search-prev")
    def handle_search_prev(self, event: Button.Pressed) -> None:
        self._step_channel_search(-1)

    @on(Button.Pressed, "#search-next")
    def handle_search_next(self, event: Button.Pressed) -> None:
        self._step_channel_search(1)

    @on(Button.Pressed, "#search-close")
    def handle_search_close(self, event: Button.Pressed) -> None:
        self.action_close_search()

    @on(Button.Pressed, "#reconnect-button")
    async def handle_reconnect_button(self, event: Button.Pressed) -> None:
        """Reconnect to the active server while keeping existing chat history."""
        await self.reconnect_current_server()

    def action_request_quit(self) -> None:
        if isinstance(self.screen, QuitScreen):
            return

        async def check_quit(quit: bool | None) -> None:
            if quit:
                await asyncio.to_thread(self._stop_irc_client)
                self.exit()

        self.push_screen(QuitScreen(), check_quit)

    def action_open_settings(self) -> None:
        if isinstance(self.screen, SettingsScreen):
            return
        self.push_screen(SettingsScreen())

    @work(group="irc-tabs", exit_on_error=False)
    async def ensure_channel_tab(self, channel):
        await self._ensure_channel_tab(channel)

    @work(group="irc-tree", exit_on_error=False)
    async def update_channel_tree(self, channel, user_list):
        await self._ensure_channel_tab(channel)
        self.add_to_tree(channel, user_list)

    @work(group="channel-topics", exclusive=False, exit_on_error=False)
    async def update_channel_topic(self, channel: str, topic: str) -> None:
        """Cache a topic received from IRC and refresh it if it is visible."""
        self.channel_topics[channel.casefold()] = topic

        try:
            tabbed = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        except (NoMatches, KeyError):
            return
        active_pane = tabbed.active_pane
        if (
            active_pane is not None
            and active_pane.name is not None
            and active_pane.name.casefold() == channel.casefold()
        ):
            self.update_topic_bar(channel)

    @work(group="private-messages", exclusive=False, exit_on_error=False)
    async def open_private_message(self, nickname) -> None:
        """Open and select a private-message tab for an IRC nickname."""
        await self.ensure_private_tab(nickname, activate=True)

    @work(group="channel-tabs", exclusive=False, exit_on_error=False)
    async def open_channel_tab(self, channel) -> None:
        await self._ensure_channel_tab(channel)
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        tabbed_content.active = self._channel_pane_id(channel)

    @work(group="channel-tabs", exclusive=False, exit_on_error=False)
    async def close_channel_tab(self, channel) -> None:
        await self._close_channel_tab(channel)

    @work(group="channel-parts", exclusive=False, exit_on_error=False)
    async def part_channel(self, channel) -> None:
        await self.irc_client.part_channel(channel)

    @work(group="whois-results", exclusive=False, exit_on_error=False)
    async def handle_whois_result(self, info: WhoisInfo) -> None:
        channel = self._active_channel_name()
        can_moderate = bool(channel and self.can_edit_topic(channel))
        nick_key = strip_status_prefixes(info.nickname).casefold()
        ignored = list(getattr(self, "ignore_masks", []) or [])
        is_ignored = any(mask.casefold() == nick_key for mask in ignored)

        async def handle_action(action: str | None) -> None:
            if action == "toggle_ignore":
                if is_ignored:
                    await self._handle_unignore_command(info.nickname)
                else:
                    await self._handle_ignore_command(info.nickname)
                return
            if not channel or getattr(self, "irc_client", None) is None:
                return
            if action == "op":
                self._run_connection_command(
                    lambda: self.irc_client.send_mode(channel, f"+o {info.nickname}")
                )
            elif action == "voice":
                self._run_connection_command(
                    lambda: self.irc_client.send_mode(channel, f"+v {info.nickname}")
                )
            elif action == "kick":
                self._run_connection_command(
                    lambda: self.irc_client.connection.kick(channel, info.nickname, "")
                )
            elif action == "ban":
                self._run_connection_command(
                    lambda: self.irc_client.ban_user(channel, info.nickname)
                )

        await self.push_screen(
            WhoisScreen(
                info,
                channel=channel,
                can_moderate=can_moderate,
                is_ignored=is_ignored,
            ),
            handle_action,
        )

    def refresh_channel_browser(self, pattern: str = "") -> None:
        """Request a quiet, safe /LIST update for the open ChannelListScreen."""
        if getattr(self, "irc_client", None) is None:
            return
        self._run_connection_command(
            lambda: self.irc_client.request_channel_browser_list(pattern)
        )

    def open_or_join_channel(self, channel: str) -> None:
        """Switch to an open channel tab or join the channel if connected."""
        if not channel:
            return
        try:
            tabbed = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
            pane_id = self._channel_pane_id(channel)
            tabbed.get_pane(pane_id)
            tabbed.active = pane_id
            return
        except NoMatches:
            pass
        if getattr(self, "irc_client", None) is not None:
            self.join_clicked_channel(channel)

    @work(group="channel-tabs", exclusive=False, exit_on_error=False)
    async def join_clicked_channel(self, channel: str) -> None:
        await self.irc_client.join_channel(channel)

    @work(group="channel-browser-progress", exclusive=True, exit_on_error=False)
    async def handle_channel_list_progress(
        self, entries: list[tuple[str, str, str]]
    ) -> None:
        """Stream partial /LIST batches into ChannelListScreen without lag."""
        if isinstance(self.screen, ChannelListScreen):
            self.screen.set_entries(entries, loading=True)

    @work(group="channel-browser", exclusive=True, exit_on_error=False)
    async def handle_channel_list_complete(
        self, entries: list[tuple[str, str, str]]
    ) -> None:
        """Update an open ChannelListScreen when RPL_LISTEND arrives."""
        if isinstance(self.screen, ChannelListScreen):
            self.screen.set_entries(entries, loading=False)

    async def open_channel_browser(self, pattern: str = "") -> None:
        """Open the lazy-loaded server channel browser without flooding Status."""
        cached = list(getattr(self.irc_client, "_channel_list_entries", []) or [])
        clean_pattern = pattern.strip()
        should_fetch = bool(clean_pattern) or not cached

        async def handle_join(selected: str | None) -> None:
            if selected and getattr(self, "irc_client", None) is not None:
                await self.irc_client.join_channel(selected)

        self.push_screen(
            ChannelListScreen(cached, filter_text=pattern, loading=should_fetch),
            handle_join,
        )
        if should_fetch:
            self.refresh_channel_browser(pattern)

    @work(group="kicked-channel", exclusive=False, exit_on_error=False)
    async def handle_local_kick(
        self,
        channel: str,
        kicker: str,
        reason: str,
    ) -> None:
        """Offer a local user a deliberate way to rejoin a kicked channel."""

        def handle_choice(rejoin: bool) -> None:
            if not rejoin:
                return
            self.notify(f"Rejoining ({channel})…", title="Textchat")
            self.irc_client.connection.join(channel)

        self.push_screen(KickedScreen(channel, kicker, reason), handle_choice)

    @work(group="irc-invites", exclusive=False, exit_on_error=False)
    async def handle_invite_sent(self, channel: str, nickname: str) -> None:
        """Confirm an outgoing IRC invitation in the UI and channel tab."""
        self.notify(f"Invited {nickname} to {channel}", title="Invite")
        try:
            pane = (
                self.get_screen("irc", IRCScreen)
                .query_one(TabbedContent)
                .get_pane(self._channel_pane_id(channel))
            )
        except NoMatches:
            return

        now = self.format_timestamp()
        self._append_message(
            pane,
            self._message_label(
                f"{now} * Invited {nickname} to {channel}",
                classes="italics",
            ),
        )

    @work(group="irc-invites", exclusive=False, exit_on_error=False)
    async def handle_incoming_invite(self, channel: str, inviter: str) -> None:
        """Notify the user of an incoming invitation and offer to join."""
        self._notify(f"{inviter} invited you to {channel}", title="Channel Invite")

        async def handle_choice(join: bool | None) -> None:
            if not join:
                return
            try:
                await self.irc_client.join_channel(channel)
            except ServerNotConnectedError:
                self._request_reconnect(
                    "Connection lost. Reconnecting… Could not join channel."
                )

        self.push_screen(InvitedScreen(channel, inviter), handle_choice)

    @work(group="connection-state", exclusive=True, exit_on_error=False)
    async def handle_connection_lost(self, reason: str = "Connection lost") -> None:
        """Kill any leftover client state and mark the UI as disconnected."""
        already_disconnected = getattr(self, "connection_lost", False) and not getattr(
            self, "_reconnecting", False
        )
        self._reconnecting = False
        self._reconnect_pending = False
        self.connection_lost = True
        self._set_disconnected_ui(True, connecting=False)
        if not already_disconnected:
            self._append_status_to_open_tabs(f"* Disconnected ({reason})")
        self.notify(
            f"{reason}. Click Reconnect to rejoin.",
            title="Disconnected",
            severity="warning",
        )

    @work(group="connection-state", exclusive=True, exit_on_error=False)
    async def handle_connection_restored(self) -> None:
        """Restore tab labels and input state once a connection is active."""
        was_disconnected = getattr(self, "connection_lost", False) or getattr(
            self, "_reconnecting", False
        )
        self.connection_lost = False
        self._reconnecting = False
        self._reconnect_pending = False
        self._set_disconnected_ui(False)
        if was_disconnected:
            self._append_status_to_open_tabs("* Reconnected")

    @work(group="send-failure-reconnect", exclusive=True, exit_on_error=False)
    async def reconnect_after_send_failure(self, server_id) -> None:
        try:
            await self.connect_saved_server(server_id, preserve_tabs=True)
        finally:
            self._reconnect_pending = False

    @work(group="macos-notifications", exclusive=False, exit_on_error=False)
    async def send_macos_notification(self, title: str, message: str) -> None:
        pending = getattr(self, "_pending_notification_tabs", None)
        tab_id = pending.popleft() if pending else None

        def handle_click() -> None:
            self._handle_notification_click(tab_id)

        await send_desktop_notification(
            title,
            message,
            on_clicked=handle_click if tab_id else None,
        )

    @work(group="macos-notification-permission", exclusive=True, exit_on_error=False)
    async def request_macos_notification_permission(self) -> None:
        """Request native-notification permission while the chat is visible."""
        if not await request_desktop_notification_permission():
            self.notify(
                "Enable notifications for Python in System Settings to receive IRC alerts.",
                title="Notifications disabled",
                severity="warning",
            )

    @work(group="irc-messages", exclusive=False, exit_on_error=False)
    async def handle_irc_message(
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
        worker = get_current_worker()
        if not worker.is_cancelled:
            await self._ensure_channel_tab(channel)
            self.irc_message(
                time,
                channel,
                sender,
                message,
                classes,
                mark_unread,
                scroll_to_end=scroll_to_end,
                allow_highlight=allow_highlight,
            )

    @work(group="irc-private-messages", exclusive=False, exit_on_error=False)
    async def handle_private_message(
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
        worker = get_current_worker()
        if not worker.is_cancelled:
            await self.received_private_message(
                time,
                sender,
                message,
                classes,
                tab_target=tab_target,
                is_self=is_self,
                scroll_to_end=scroll_to_end,
            )

    @work(group="irc-actions", exclusive=False, exit_on_error=False)
    async def handle_irc_action(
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
        worker = get_current_worker()
        if not worker.is_cancelled:
            await self._ensure_channel_tab(channel)
            self.irc_action(
                time,
                channel,
                sender,
                action,
                mark_unread=mark_unread,
                scroll_to_end=scroll_to_end,
                allow_highlight=allow_highlight,
            )

    @work(group="irc-private-actions", exclusive=False, exit_on_error=False)
    async def handle_private_action(
        self,
        time,
        sender,
        action,
        *,
        tab_target=None,
        is_self=False,
        scroll_to_end=False,
    ):
        worker = get_current_worker()
        if not worker.is_cancelled:
            await self.received_private_action(
                time,
                sender,
                action,
                tab_target=tab_target,
                is_self=is_self,
                scroll_to_end=scroll_to_end,
            )

    @work(group="irc-presence", exclusive=False, exit_on_error=False)
    async def handle_user_away(
        self, nickname: str, away_message: str | None, timestamp: str
    ) -> None:
        """Update cached away state, sidebar indicator, and open PM tab."""
        nick_key = strip_status_prefixes(nickname).casefold()
        if away_message:
            self.away_users[nick_key] = away_message
            status = f"{timestamp} * {nickname} is away ({away_message})"
        else:
            self.away_users.pop(nick_key, None)
            status = f"{timestamp} * {nickname} is back"

        if self.selected_sidebar_channel:
            users = self.channel_users.get(self.selected_sidebar_channel, set())
            if any(
                strip_status_prefixes(user).casefold() == nick_key for user in users
            ):
                channel = self.selected_sidebar_channel
                node = self.node_list.get(self.selected_sidebar_channel)
                if node is not None and isinstance(node.data, dict):
                    channel = node.data.get("id", channel)
                self._render_user_sidebar(channel)

        self._append_pm_status_if_open(nickname, status)

    @work(group="irc-presence", exclusive=False, exit_on_error=False)
    async def handle_user_account(
        self, nickname: str, account: str | None, timestamp: str
    ) -> None:
        """Update cached account state and log in an open PM tab if present."""
        nick_key = strip_status_prefixes(nickname).casefold()
        if account:
            self.user_accounts[nick_key] = account
            status = f"{timestamp} * {nickname} identified as {account}"
        else:
            self.user_accounts.pop(nick_key, None)
            status = f"{timestamp} * {nickname} logged out of account"

        self._append_pm_status_if_open(nickname, status)

    @work(group="irc-presence", exclusive=False, exit_on_error=False)
    async def handle_user_mode(
        self,
        target: str,
        modes_change: str,
        setter: str,
        active_modes: str,
        timestamp: str,
        *,
        is_snapshot: bool = False,
    ) -> None:
        """Display a user mode update in the active conversation tab or notify."""
        if is_snapshot:
            summary = f"{timestamp} * User modes for {target}: {modes_change}"
        else:
            mode_suffix = f" (active: +{active_modes})" if active_modes else ""
            summary = (
                f"{timestamp} * {setter} sets user mode "
                f"{modes_change} on {target}{mode_suffix}"
            )

        try:
            pane = (
                self.get_screen("irc", IRCScreen).query_one(TabbedContent).active_pane
            )
        except NoMatches:
            pane = None

        if pane is not None and pane.name:
            self._append_message(pane, self._message_label(summary, classes="italics"))
        else:
            self.notify(summary)

    @work(group="irc-status", exclusive=False, exit_on_error=False)
    async def handle_server_status(
        self,
        timestamp: str,
        source: str,
        message: str,
        *,
        classes: str | None = "italics",
        mark_unread: bool = False,
        notify_severity: str | None = None,
    ) -> None:
        """Log a server banner, MOTD line, server notice, or IRC error."""
        line = (
            f"{timestamp} [{source}] {message}"
            if source
            else f"{timestamp} * {message}"
        )
        pane = await self._ensure_server_status_tab()
        if pane is not None:
            self._append_message(
                pane,
                self._message_label(line, classes=classes),
            )
            if mark_unread:
                self._mark_tab_unread_if_inactive(pane)

        if notify_severity is not None:
            self.notify(message, severity=notify_severity)

    async def on_unmount(self) -> None:
        await asyncio.to_thread(self._stop_irc_client)


def _macos_event_loop():
    """Create an asyncio loop which can receive macOS notification callbacks."""
    from ctypes import cdll
    from ctypes import util

    appkit = util.find_library("AppKit")
    if appkit is None:
        raise RuntimeError("Unable to load macOS AppKit framework")
    cdll.LoadLibrary(appkit)

    from rubicon.objc.eventloop import RubiconEventLoop

    return RubiconEventLoop()


def main():
    app = TextChat()

    try:
        if sys.platform == "darwin":
            app.run(loop=_macos_event_loop())
        else:
            app.run()
    finally:
        app._stop_irc_client()


if __name__ == "__main__":
    main()

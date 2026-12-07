import asyncio
import hashlib
import re
import sys
from datetime import datetime
from pathlib import Path

from irc.client import ServerNotConnectedError
from rich.style import Style
from rich.text import Text
from textchat.client import IRCApp
from textchat.client import WhoisInfo
from textchat.db.base import create_table
from textchat.db.db import ChannelOperations
from textchat.notifications import request_desktop_notification_permission
from textchat.notifications import send_desktop_notification
from textchat.screens.invited import InvitedScreen
from textchat.screens.irc import IRCScreen
from textchat.screens.kicked import KickedScreen
from textchat.screens.networks import NetworkPickerScreen
from textchat.screens.quit import QuitScreen
from textchat.screens.settings import SettingsScreen
from textchat.screens.whois import WhoisScreen
from textchat.utils.channels import load_channels
from textchat.utils.chatlog import ChatLogger
from textchat.utils.clipboard import copy_to_system_clipboard
from textchat.utils.clipboard import read_from_system_clipboard
from textchat.utils.nickcomplete import NickCompletion
from textchat.widgets.channeltree import ChannelTree
from textchat.widgets.chatmessage import ChatMessage
from textchat.widgets.input import ChatInput
from textchat.widgets.usertree import UserTree
from textual import on
from textual import work
from textual.app import App
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.widgets import Label
from textual.widgets import Static
from textual.widgets import TabbedContent
from textual.widgets import TabPane
from textual.widgets._content_switcher import ContentSwitcher
from textual.widgets._tabbed_content import ContentTabs
from textual.worker import get_current_worker


class TextChat(App):
    # Resolve beside this module so running from the repository and from an
    # installed package use the same responsive stylesheet.
    CSS_PATH = Path(__file__).with_name("irc.tcss")
    URL_PATTERN = re.compile(r"https?://[^\s<>\"']+")
    MESSAGE_PREFIX_PATTERN = re.compile(
        r"^(?P<time>\d{1,2}:\d{2}) <(?P<nickname>[^>]+)> "
    )
    IRC_COLOR_PATTERN = re.compile(
        r"(?P<foreground>\d{1,2})(?:,(?P<background>\d{1,2}))?"
    )
    IRC_COLORS = (
        "#ffffff",  # white
        "#000000",  # black
        "#00007f",  # blue
        "#009300",  # green
        "#ff0000",  # red
        "#7f0000",  # brown
        "#9c009c",  # purple
        "#fc7f00",  # orange
        "#ffff00",  # yellow
        "#00fc00",  # light green
        "#009393",  # cyan
        "#00ffff",  # light cyan
        "#0000fc",  # light blue
        "#ff00ff",  # pink
        "#7f7f7f",  # grey
        "#d2d2d2",  # light grey
    )
    IRC_EXTENDED_COLORS = (
        "#470000",
        "#472100",
        "#474700",
        "#324700",
        "#004700",
        "#00472c",
        "#004747",
        "#002747",
        "#000047",
        "#2e0047",
        "#470047",
        "#47002a",
        "#740000",
        "#743a00",
        "#747400",
        "#517400",
        "#007400",
        "#007449",
        "#007474",
        "#004074",
        "#000074",
        "#4b0074",
        "#740074",
        "#740045",
        "#b50000",
        "#b56300",
        "#b5b500",
        "#7db500",
        "#00b500",
        "#00b571",
        "#00b5b5",
        "#0063b5",
        "#0000b5",
        "#7500b5",
        "#b500b5",
        "#b5006b",
        "#ff0000",
        "#ff8c00",
        "#ffff00",
        "#b2ff00",
        "#00ff00",
        "#00ffa0",
        "#00ffff",
        "#008cff",
        "#0000ff",
        "#a500ff",
        "#ff00ff",
        "#ff0098",
        "#ff5959",
        "#ffb459",
        "#ffff71",
        "#cfff60",
        "#6fff6f",
        "#65ffc9",
        "#6dffff",
        "#59b4ff",
        "#5959ff",
        "#c459ff",
        "#ff66ff",
        "#ff59bc",
        "#ff9c9c",
        "#ffd39c",
        "#ffff9c",
        "#e2ff9c",
        "#9cff9c",
        "#9cffdb",
        "#9cffff",
        "#9cd3ff",
        "#9c9cff",
        "#dc9cff",
        "#ff9cff",
        "#ff94d3",
        "#000000",
        "#131313",
        "#282828",
        "#363636",
        "#4d4d4d",
        "#656565",
        "#818181",
        "#9f9f9f",
        "#bcbcbc",
        "#e2e2e2",
        "#ffffff",
    )
    NICK_COLORS = (
        "#d14f4f",
        "#f54d36",
        "#f5815d",
        "#d1692e",
        "#f5a65d",
        "#f5a836",
        "#d1ad4f",
        "#f5d636",
        "#f5ef5d",
        "#c4d12e",
        "#d6f55d",
        "#b8f536",
        "#98d14f",
        "#8af536",
        "#8ef55d",
        "#4fd12e",
        "#69f55d",
        "#36f53d",
        "#4fd164",
        "#36f56b",
        "#5df59a",
        "#2ed183",
        "#5df5be",
        "#36f5c7",
        "#4fd1c2",
        "#36f5f5",
        "#5de3f5",
        "#2eaad1",
        "#5dbef5",
        "#3699f5",
        "#4f83d1",
        "#366bf5",
        "#5d75f5",
        "#2e35d1",
        "#695df5",
        "#5c36f5",
        "#794fd1",
        "#8a36f5",
        "#b25df5",
        "#9d2ed1",
        "#d65df5",
        "#e636f5",
        "#d14fcc",
        "#f536d6",
        "#f55dca",
        "#d12e90",
        "#f55da6",
        "#f5367b",
        "#d14f6f",
        "#f5364d",
    )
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

    async def on_mount(self) -> None:
        await create_table()
        self.request_macos_notification_permission()
        self.channel_ops = ChannelOperations()
        self.spellcheck_settings = await self.channel_ops.get_spellcheck_settings()
        self.sidebar_color = await self.channel_ops.get_sidebar_color()
        self.logging_settings = await self.channel_ops.get_logging_settings()
        self.chat_logger = ChatLogger(
            enabled=self.logging_settings["enabled"],
            directory=self.logging_settings["directory"],
        )
        self.active_network_name = "default"

        self.channel_list = None
        # IRC prefixes are per-channel: the same nick may be in one channel but
        # not another. Keep the list that powers the sidebar and completion in
        # the same channel-scoped structure.
        self.channel_users = {}
        self.channel_topics = {}
        self.node_list = {}
        self.selected_sidebar_channel = None
        self.tab_drafts = {}
        self.unread_tabs = set()
        self.unread_counts = {}
        self.notification_counts = {}
        self.active_server_id = None
        self._reconnect_pending = False
        self.action_list = [
            "/join",
            "/part",
            "/msg",
            "/whois",
            "/close",
            "/kick",
            "/invite",
            "/nick",
            "/me",
        ]
        self.irc_screen = self.get_screen("irc", IRCScreen)
        self.apply_sidebar_color()

        servers = await self.channel_ops.get_servers()
        if not servers:
            self.switch_mode("settings")
            return

        await self.show_network_picker()

    def apply_sidebar_color(self):
        """Apply the saved color to both live sidebar trees."""
        try:
            irc_screen = self.get_screen("irc", IRCScreen)
            for tree_type in (ChannelTree, UserTree):
                irc_screen.query_one(tree_type).styles.color = self.sidebar_color
        except NoMatches:
            # The settings screen can be displayed before the IRC screen mounts.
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

    @on(ChatInput.Changed)
    def save_active_tab_draft(self, event: ChatInput.Changed) -> None:
        """Keep the current input text with its active channel or PM tab."""
        try:
            tabbed = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        except NoMatches:
            # Textual can emit a final Changed event while the IRC screen is
            # being removed during shutdown, after its tab container is gone.
            return
        pane = tabbed.active_pane

        if pane is not None and pane.id is not None:
            self.tab_drafts[pane.id] = event.value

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

    def _make_irc_client(self, server, channels):
        return IRCApp(
            self,
            server_list=[(server.connection_address, server.port)],
            nickname=server.nickname,
            realname=server.nickname,
            ident_password=server.password,
            znc_username=server.znc_username,
            znc_network=server.znc_network,
            use_tls=server.use_tls,
            channels=channels,
            sasl_login=server.sasl_login,
        )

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
        return nickname.lstrip("@+%&~").casefold()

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
                TabPane(channel, Label(), name=channel, id=pane_id)
            )

    @work(group="irc-tabs", exit_on_error=False)
    async def ensure_channel_tab(self, channel):
        await self._ensure_channel_tab(channel)

    @work(group="irc-tree", exit_on_error=False)
    async def update_channel_tree(self, channel, user_list):
        await self._ensure_channel_tab(channel)
        self.add_to_tree(channel, user_list)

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

        prefix = match.group(1).lstrip("@+%&~")
        users = self.channel_users.get(channel, set())

        candidates = sorted(
            {
                user.lstrip("@+%&~")
                for user in users
                if user.lstrip("@+%&~").casefold().startswith(prefix.casefold())
            },
            key=str.casefold,
        )
        if not candidates:
            return False

        before = before_cursor[: match.start()]
        after = chat_input.value[chat_input.cursor_position :]
        suffix = ": " if match.start() == 0 else ""
        replacement = candidates[0] + suffix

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

    @classmethod
    def _message_text(cls, message):
        text = cls._parse_irc_formatting(message)
        rendered_message = text.plain

        # Use a stable, readable color for each nick. ``hash()`` is avoided
        # because Python randomizes it between application launches.
        prefix = cls.MESSAGE_PREFIX_PATTERN.match(rendered_message)
        if prefix is not None:
            nickname = prefix.group("nickname")
            digest = hashlib.blake2b(
                nickname.casefold().encode("utf-8"),
                digest_size=4,
            ).digest()
            color_index = int.from_bytes(digest, "big") % len(cls.NICK_COLORS)
            text.stylize("dim", prefix.start(), prefix.start("nickname"))
            text.stylize(
                f"bold {cls.NICK_COLORS[color_index]}",
                prefix.start("nickname"),
                prefix.end("nickname"),
            )
            text.stylize(
                Style.from_meta({"pm": nickname}),
                prefix.start("nickname"),
                prefix.end("nickname"),
            )
            text.stylize("dim", prefix.end("nickname"), prefix.end())

        for match in cls.URL_PATTERN.finditer(rendered_message):
            url = match.group().rstrip(".,!?;:)]}")
            if not url:
                continue

            start = match.start()
            end = start + len(url)
            text.stylize("underline cyan", start, end)
            text.stylize(f"link {url}", start, end)

        return text

    _IRC_TOGGLE_ATTRIBUTES = {
        "\x02": "bold",
        "\x16": "reverse",
        "\x1d": "italic",
        "\x1e": "strike",
        "\x1f": "underline",
    }

    @classmethod
    def _parse_irc_color(cls, message, index, foreground, background):
        """Parse an optional mIRC color pair after ``\\x03`` and return new state."""
        color_match = cls.IRC_COLOR_PATTERN.match(message, index)
        if color_match is None:
            return None, None, index

        foreground = cls._irc_color(int(color_match["foreground"]))
        background_code = color_match["background"]
        if background_code is not None:
            background = cls._irc_color(int(background_code))
        return foreground, background, color_match.end()

    @classmethod
    def _parse_irc_formatting(cls, message):
        """Convert IRC control codes in *message* into Rich styles.

        IRC formatting is stateful: a color or emphasis control applies until
        the matching control is sent again or a reset (``\\x0f``) appears.
        Building the ``Text`` one run at a time removes those non-printing
        controls while preserving the style active for each visible character.
        """
        text = Text()
        state = {
            "color": None,
            "bgcolor": None,
            "bold": False,
            "italic": False,
            "underline": False,
            "reverse": False,
            "strike": False,
        }
        index = 0
        run_start = 0

        def append_run(end):
            if end != run_start:
                text.append(message[run_start:end], style=Style(**state))

        while index < len(message):
            control = message[index]
            if control not in "\x02\x03\x0f\x16\x1d\x1e\x1f":
                index += 1
                continue

            append_run(index)
            index += 1
            run_start = index

            toggle_attr = cls._IRC_TOGGLE_ATTRIBUTES.get(control)
            if toggle_attr is not None:
                state[toggle_attr] = not state[toggle_attr]
            elif control == "\x03":
                color, bgcolor, index = cls._parse_irc_color(
                    message, index, state["color"], state["bgcolor"]
                )
                state["color"] = color
                state["bgcolor"] = bgcolor
                run_start = index
            elif control == "\x0f":
                for key in state:
                    state[key] = None if key in ("color", "bgcolor") else False

        append_run(len(message))
        return text

    @classmethod
    def _irc_color(cls, code):
        """Return the fixed RGB color for an IRC color code.

        The first 16 mIRC colors are conventionally themeable. Colors 16-98
        are the standard fixed extended palette, while 99 selects the default
        foreground or background color.
        """
        if code < len(cls.IRC_COLORS):
            return cls.IRC_COLORS[code]
        if code < len(cls.IRC_COLORS) + len(cls.IRC_EXTENDED_COLORS):
            return cls.IRC_EXTENDED_COLORS[code - len(cls.IRC_COLORS)]
        return None

    @classmethod
    def _message_label(cls, message, classes=None):
        return ChatMessage(cls._message_text(message), markup=False, classes=classes)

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

    def _append_message(self, pane, message_label, *, scroll_to_end: bool = False):
        """Mount a message and optionally scroll to the bottom after layout."""
        pane.mount(message_label)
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

        unread_count = self.unread_counts.get(pane.id, 0)
        notification_count = self.notification_counts.get(pane.id, 0)
        label = pane.name
        if unread_count:
            label += f" ({unread_count})"
        if notification_count:
            label += f"(*{notification_count})"
        if tab.label_text != label:
            tab.label = label

    def _mark_tab_unread_if_inactive(self, pane, notification: bool = False) -> None:
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        if tabbed_content.active_pane is not pane:
            self._set_tab_unread(pane, True, notification=notification)

    def update_topic_bar(self, channel: str | None) -> None:
        """Render the active channel's cached IRC topic below the sidebar."""
        try:
            topic_bar = self.get_screen("irc", IRCScreen).query_one(
                "#topic-bar", Static
            )
        except NoMatches:
            return

        if not channel or channel[0] not in "#&!+":
            topic_bar.update("No channel selected")
            return

        topic = self.channel_topics.get(channel.casefold(), "")
        topic_bar.update(f"({channel}) {topic or 'No topic set'}")

    @work(group="channel-topics", exclusive=False, exit_on_error=False)
    async def update_channel_topic(self, channel: str, topic: str) -> None:
        """Cache a topic received from IRC and refresh it if it is visible."""
        self.channel_topics[channel.casefold()] = topic

        try:
            tabbed = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        except NoMatches:
            return
        active_pane = tabbed.active_pane
        if (
            active_pane is not None
            and active_pane.name is not None
            and active_pane.name.casefold() == channel.casefold()
        ):
            self.update_topic_bar(channel)

    @on(TabbedContent.TabActivated)
    def clear_active_tab_unread(self, event: TabbedContent.TabActivated) -> None:
        """Read a tab as soon as the user switches to it."""
        self._set_tab_unread(event.pane, False)
        self.update_topic_bar(event.pane.name)
        if event.pane.name and event.pane.name[0] in "#&!+":
            self.select_sidebar_channel(event.pane.name, activate_tab=False)
        else:
            self.selected_sidebar_channel = None
            self._clear_user_sidebar()
        chat_input = self.get_screen("irc", IRCScreen).query_one(ChatInput)
        draft = self.tab_drafts.get(event.pane.id, "")
        chat_input.value = draft
        chat_input.cursor_position = len(draft)
        chat_input.nick_completion = None
        self.call_after_refresh(
            event.tabbed_content.scroll_end,
            animate=False,
            force=True,
        )

    def _stop_irc_client(self) -> None:
        """Disconnect and stop the active IRC client if one exists."""
        stop = getattr(getattr(self, "irc_client", None), "stop", None)
        if callable(stop):
            stop()

    def action_request_quit(self) -> None:
        if isinstance(self.screen, QuitScreen):
            return

        async def check_quit(quit: bool | None) -> None:
            if quit:
                await asyncio.to_thread(self._stop_irc_client)
                self.exit()

        self.push_screen(QuitScreen(), check_quit)

    def action_open_settings(self) -> None:
        self.push_screen(SettingsScreen())

    async def show_network_picker(self) -> None:
        """Show saved profiles and connect only after the user selects one."""
        servers = await self.channel_ops.get_servers()
        if not servers:
            self.switch_mode("settings")
            return

        def connect_selected(selection: int | str) -> None:
            if selection == "settings":
                self.action_open_settings()
            elif isinstance(selection, int):
                self.call_after_refresh(self.connect_saved_server, selection)

        self.push_screen(NetworkPickerScreen(servers), connect_selected)

    async def action_close_current_tab(self) -> None:
        """Hide the active tab without parting the ZNC channel."""
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        active_pane = tabbed_content.active_pane
        if active_pane is None or not active_pane.name:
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

    @work(group="private-messages", exclusive=False, exit_on_error=False)
    async def open_private_message(self, nickname) -> None:
        """Open and select a private-message tab for an IRC nickname."""
        nickname = nickname.lstrip("@+%&~")
        if not nickname:
            return

        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        pane_id = self._private_pane_id(nickname)
        try:
            tabbed_content.get_pane(pane_id)
        except NoMatches:
            await tabbed_content.add_pane(
                TabPane(nickname, Label(), name=nickname, id=pane_id)
            )
        tabbed_content.active = pane_id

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

    @work(group="whois-results", exclusive=False, exit_on_error=False)
    async def handle_whois_result(self, info: WhoisInfo) -> None:
        await self.push_screen(WhoisScreen(info))

    async def action_return_home(self) -> None:
        """Return from settings without replacing an active IRC connection."""
        if hasattr(self, "irc_client"):
            if isinstance(self.screen, SettingsScreen):
                await self.pop_screen()
            return

        if self.current_mode == "settings":
            self.switch_mode("irc")
        await self.show_network_picker()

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
            nickname.lstrip("@+%&~"),
            reason.strip(),
        )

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

        now = datetime.now().strftime("%H:%M")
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

    def _request_reconnect(self, message: str) -> bool:
        """Start one reconnect worker after an attempted send has failed."""
        if (
            self._reconnect_pending
            or self.active_server_id is None
            or not hasattr(self, "irc_client")
        ):
            return False

        self._reconnect_pending = True
        self.notify(message, title="Textchat")
        self.reconnect_after_send_failure(self.active_server_id)
        return True

    @work(group="send-failure-reconnect", exclusive=True, exit_on_error=False)
    async def reconnect_after_send_failure(self, server_id) -> None:
        try:
            await self.connect_saved_server(server_id)
        finally:
            self._reconnect_pending = False

    async def _reset_connection_view(self) -> None:
        """Remove the previous server's tabs and sidebars before reconnecting."""
        try:
            irc_screen = self.get_screen("irc", IRCScreen)
            tabbed_content = irc_screen.query_one(TabbedContent)
            channel_tree = irc_screen.query_one(ChannelTree)
            user_tree = irc_screen.query_one(UserTree)
        except NoMatches:
            return

        switcher = tabbed_content.get_child_by_type(ContentSwitcher)
        panes = [pane for pane in switcher.children if isinstance(pane, TabPane)]
        for pane in panes:
            if pane.id is not None:
                await tabbed_content.remove_pane(pane.id)

        channel_tree.clear()
        user_tree.reset("Users")
        user_tree.root.expand()
        self.channel_users.clear()
        self.channel_topics.clear()
        self.node_list.clear()
        self.selected_sidebar_channel = None
        self.unread_tabs.clear()
        self.unread_counts.clear()
        self.notification_counts.clear()
        self.channel_list = None

    @staticmethod
    def _network_log_name(server) -> str:
        name = (
            server.profile_name
            or server.connection_address
            or server.server_address
            or "default"
        )
        if server.znc_network and server.znc_network not in name:
            return f"{name}-{server.znc_network}"
        return name

    async def connect_saved_server(self, server_id) -> None:
        """Make one saved profile active and reconnect the single IRC client."""
        server = await self.channel_ops.get_server_info(server_id)
        if server is None:
            self.notify("That server profile no longer exists.")
            return

        await self.channel_ops.set_active_server(server.id)
        self.active_server_id = server.id
        self.active_network_name = self._network_log_name(server)

        await asyncio.to_thread(self._stop_irc_client)

        irc_screen = self.get_screen("irc", IRCScreen)
        if self.screen is not irc_screen:
            # Always return to the installed IRC screen. Switching modes here
            # would create a second, empty IRCScreen while channel tabs are
            # added to this installed instance.
            await self.push_screen("irc")

        await self._reset_connection_view()
        channels = await load_channels(server.id)
        for channel in channels:
            await self._ensure_channel_tab(channel)

        self.irc_client = self._make_irc_client(server, channels)
        self.irc_client.start_event_loop()

    async def _handle_chat_command(self, message) -> None:
        """Dispatch commands handled by Textchat itself."""
        command, _, argument = message.partition(" ")
        match command:
            case "/join":
                await self.irc_client._intercept_join(message)

            case "/part":
                if argument.strip():
                    await self.irc_client._intercept_part(message)
                else:
                    await self.part_current_channel()

            case "/whois":
                await self.irc_client._intercept_whois(message)

            case "/close":
                await self.action_close_current_tab()

            case "/kick":
                if argument.lstrip().startswith(("#", "&", "!", "+")):
                    await self.irc_client._intercept_kick(message)
                else:
                    await self.kick_from_current_channel(argument)

            case "/invite":
                await self.invite_to_channel(argument)

            case "/nick":
                await self.irc_client._intercept_nick(message)

            case "/me":
                await self._send_action(argument.strip())

            case "/msg":
                await self.irc_client._intercept_msg(message)

            case _:
                self.notify(f"Unknown command: {command}")

    async def _send_plain_message(self, message) -> None:
        """Send and render a non-command message in the active tab."""
        try:
            self.tab = (
                self.get_screen("irc", IRCScreen).query_one(TabbedContent).active_pane
            )
        except NoMatches:
            return

        if self.tab is None or not self.tab.name:
            return

        try:
            self.irc_client.connection.privmsg(
                self.tab.name.replace("@", "").replace("+", ""),
                message,
            )
        except ServerNotConnectedError:
            self._request_reconnect(
                "Connection lost. Reconnecting… Message was not sent."
            )
            return
        now = datetime.now().strftime("%H:%M")
        self._append_message(
            self.tab,
            self._message_label(f"{now} <{self.irc_client.nickname}> {message}"),
            scroll_to_end=True,
        )

    async def display_sent_private_message(self, nickname: str, message: str) -> None:
        """Open a direct-message tab and display a successfully sent message."""
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        pane_id = self._private_pane_id(nickname)
        try:
            pane = tabbed_content.get_pane(pane_id)
        except NoMatches:
            await tabbed_content.add_pane(
                TabPane(nickname, Label(), name=nickname, id=pane_id)
            )
            pane = tabbed_content.get_pane(pane_id)

        tabbed_content.active = pane_id
        now = datetime.now().strftime("%H:%M")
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

        try:
            self.tab = (
                self.get_screen("irc", IRCScreen).query_one(TabbedContent).active_pane
            )
        except NoMatches:
            return

        if self.tab is None or not self.tab.name:
            return

        try:
            self.irc_client.connection.action(
                self.tab.name.replace("@", "").replace("+", ""),
                action,
            )
        except ServerNotConnectedError:
            self._request_reconnect(
                "Connection lost. Reconnecting… Action was not sent."
            )
            return

        now = datetime.now().strftime("%H:%M")
        self._append_message(
            self.tab,
            self._message_label(
                f"{now} * {self.irc_client.nickname} {action}",
                classes="italics",
            ),
            scroll_to_end=True,
        )

    @on(ChatInput.Submitted)
    async def send_message(self, event) -> None:
        try:
            chat_input = self.get_screen("irc", IRCScreen).query_one(ChatInput)
        except NoMatches:
            return

        chat_input.value = ""
        message = event.value.strip()
        if not message:
            return

        command = message.split(maxsplit=1)[0]
        if command in self.action_list:
            await self._handle_chat_command(message)
        else:
            await self._send_plain_message(message)

    def get_channel_list(self):
        if self.channel_list is None:
            return None

        return self.channel_list

    def _notify(self, message: str, title: str) -> None:
        """Show Textual's notice and, on macOS, a native desktop notification."""
        self.notify(message, title=title)
        self.send_macos_notification(title, message)

    @work(
        group="macos-notifications",
        exclusive=False,
        exit_on_error=False,
    )
    async def send_macos_notification(self, title: str, message: str) -> None:
        await send_desktop_notification(title, message)

    @work(
        group="macos-notification-permission",
        exclusive=True,
        exit_on_error=False,
    )
    async def request_macos_notification_permission(self) -> None:
        """Request native-notification permission while the chat is visible."""
        if not await request_desktop_notification_permission():
            self.notify(
                "Enable notifications for Python in System Settings to receive IRC alerts.",
                title="Notifications disabled",
                severity="warning",
            )

    def irc_message(
        self,
        time,
        channel,
        sender,
        message,
        classes,
        mark_unread=True,
    ):
        self.tab = (
            self.get_screen("irc", IRCScreen)
            .query_one(TabbedContent)
            .get_pane(channel.replace("#", "").lower())
        )

        notification = self.irc_client.nickname in message
        if notification:
            self._notify(f"{time} <{sender}> {message}", title=channel)

        self._append_message(
            self.tab,
            self._message_label(
                f"{time} <{sender}> {message}",
                classes="highlight" if notification else classes,
            ),
            scroll_to_end=notification,
        )

        if mark_unread:
            self._mark_tab_unread_if_inactive(self.tab, notification=notification)

    async def received_private_message(self, time, sender, message, classes):
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        pane_id = self._private_pane_id(sender)

        try:
            self.tab = tabbed_content.get_pane(pane_id)
        except NoMatches:
            await tabbed_content.add_pane(
                TabPane(sender, Label(), name=sender, id=pane_id)
            )
            self.tab = tabbed_content.get_pane(pane_id)

        self._append_message(
            self.tab,
            self._message_label(
                f"{time} <{sender}> {message}",
                classes=classes,
            ),
        )
        if tabbed_content.active_pane != self.tab:
            self._notify(f"<{sender}> {message}", title="Private Message")
        self._mark_tab_unread_if_inactive(self.tab, notification=True)

    def irc_action(self, time, channel, sender, action):
        """Render a CTCP ACTION received in a channel."""
        self.tab = (
            self.get_screen("irc", IRCScreen)
            .query_one(TabbedContent)
            .get_pane(channel.replace("#", "").lower())
        )
        notification = self.irc_client.nickname in action
        line = f"{time} * {sender} {action}"
        if notification:
            self._notify(line, title=channel)

        self._append_message(
            self.tab,
            self._message_label(
                line,
                classes="highlight" if notification else "italics",
            ),
            scroll_to_end=notification,
        )
        self._mark_tab_unread_if_inactive(self.tab, notification=notification)

    async def received_private_action(self, time, sender, action):
        """Render a CTCP ACTION received in a private-message tab."""
        tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
        line = f"{time} * {sender} {action}"
        pane_id = self._private_pane_id(sender)

        try:
            self.tab = tabbed_content.get_pane(pane_id)
        except NoMatches:
            await tabbed_content.add_pane(
                TabPane(sender, Label(), name=sender, id=pane_id)
            )
            self.tab = tabbed_content.get_pane(pane_id)

        self._append_message(
            self.tab,
            self._message_label(line, classes="italics"),
        )
        if tabbed_content.active_pane != self.tab:
            self._notify(line, title="Private Message")
        self._mark_tab_unread_if_inactive(self.tab, notification=True)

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
        for user in sorted(
            users,
            key=lambda nickname: nickname.lstrip("@+%&~").casefold(),
        ):
            tree.root.add_leaf(user, data={"id": user, "kind": "user"})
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

    @work(group="irc-messages", exclusive=False, exit_on_error=False)
    async def handle_irc_message(
        self,
        time,
        channel,
        sender,
        message,
        classes,
        mark_unread=True,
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
            )

    @work(
        group="irc-private-messages",
        exclusive=False,
        exit_on_error=False,
    )
    async def handle_private_message(self, time, sender, message, classes):
        worker = get_current_worker()

        if not worker.is_cancelled:
            await self.received_private_message(time, sender, message, classes)

    @work(group="irc-actions", exclusive=False, exit_on_error=False)
    async def handle_irc_action(self, time, channel, sender, action):
        worker = get_current_worker()

        if not worker.is_cancelled:
            await self._ensure_channel_tab(channel)
            self.irc_action(time, channel, sender, action)

    @work(group="irc-private-actions", exclusive=False, exit_on_error=False)
    async def handle_private_action(self, time, sender, action):
        worker = get_current_worker()

        if not worker.is_cancelled:
            await self.received_private_action(time, sender, action)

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

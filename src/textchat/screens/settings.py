from sqlalchemy.exc import IntegrityError
from textchat.db.base import create_table
from textual import on
from textual.app import ComposeResult
from textual.color import Color
from textual.color import ColorParseError
from textual.containers import Horizontal
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Button
from textual.widgets import Checkbox
from textual.widgets import Footer
from textual.widgets import Input
from textual.widgets import Label
from textual.widgets import Select

from ..db.db import ChannelOperations
from ..db.db import DEFAULT_SCROLLBACK_LIMIT
from ..db.db import DEFAULT_TIMESTAMP_FORMAT
from ..db.db import MAX_BACKFILL_LINES
from ..db.db import MAX_SCROLLBACK_LIMIT
from ..db.db import MIN_SCROLLBACK_LIMIT
from ..utils.channels import load_channels
from ..utils.chatlog import default_log_directory
from ..widgets.address import ServerAddress
from ..widgets.address import ServerPort
from ..widgets.channels import Channels
from ..widgets.nickname import Nickname
from ..widgets.password import Password
from .directory_picker import DirectoryPickerScreen
from .shortcuts import KeyboardShortcutsScreen
from .shortcuts import SlashCommandsScreen


class SettingsScreen(Screen):
    """Create, select, and edit saved IRC server profiles."""

    def __init__(self):
        super().__init__()
        self.channel_ops = ChannelOperations()
        self.selected_server_id = None
        self._loading_profile = False

    def compose(self) -> ComposeResult:
        with Vertical(id="settings-form"):
            yield Label("Help & guides", classes="settings-title")
            yield Label(
                "Browse every keyboard shortcut and IRC slash command in TextChat.",
                classes="settings-help",
            )
            with Horizontal(id="settings-help-actions"):
                yield Button("Keyboard shortcuts", id="view-shortcuts")
                yield Button("Slash commands", id="view-commands")
            yield Label("IRC server profiles", classes="settings-title")
            yield Label(
                "Choose a saved server to edit it, or create a new profile. "
                "Channels are optional; ZNC restores its configured channels.",
                classes="settings-help",
            )
            yield Label("Saved servers", classes="settings-label")
            yield Select(
                [],
                prompt="New server",
                allow_blank=True,
                id="server-selector",
            )
            with Horizontal(id="profile-actions"):
                yield Button("New server", id="new-server")
                yield Button("Save", id="save")
                yield Button("Save and reconnect", id="connect", variant="primary")
                yield Button(
                    "Delete",
                    id="delete-server",
                    variant="error",
                    disabled=True,
                )
            yield Label("Profile name", classes="settings-label")
            yield Input(placeholder="e.g. Libera or Personal ZNC", id="profile_name")
            yield Label("Server", classes="settings-label")
            yield ServerAddress(placeholder="irc.example.net")
            yield ServerPort(placeholder="Port (for example, 6697)", type="integer")
            yield Label("Nickname", classes="settings-label")
            yield Nickname(placeholder="Your nickname")
            yield Label("ZNC (optional)", classes="settings-label")
            yield Input(placeholder="ZNC username (optional)", id="znc_username")
            yield Input(placeholder="ZNC network (optional)", id="znc_network")
            yield Checkbox("Use TLS", False, id="use_tls")
            yield Checkbox("Verify TLS certificate", True, id="verify_tls")
            yield Label("Channels (optional)", classes="settings-label")
            yield Channels(placeholder="#channel, #another-channel")
            yield Label("Password (optional)", classes="settings-label")
            yield Password(placeholder="Server or ZNC password", password=True)
            yield Checkbox("SASL", False, id="sasl_login")
            yield Label("Appearance", classes="settings-title")
            yield Label(
                "Sidebar color accepts a CSS color name or hex value, for example "
                "green or #00aa00.",
                classes="settings-help",
            )
            yield Label("Sidebar text color", classes="settings-label")
            yield Input(value="green", id="sidebar_color")
            yield Checkbox(
                "Sort user list by role (ops, voice, etc. first)",
                False,
                id="sort_users_by_role",
            )
            yield Button("Save appearance", id="save-appearance")
            yield Label("Spell check", classes="settings-title")
            yield Label(
                "Underlines appear after you pause typing. F2 accepts a suggestion "
                "and cycles through alternatives; F3 learns the word at the cursor.",
                classes="settings-help",
            )
            yield Checkbox("Enable spell check", True, id="spellcheck_enabled")
            yield Label("Underline delay (milliseconds)", classes="settings-label")
            yield Input(value="500", type="integer", id="spellcheck_delay_ms")
            yield Label("Maximum F2 suggestions", classes="settings-label")
            yield Input(value="3", type="integer", id="spellcheck_suggestion_limit")
            yield Label(
                "Personal dictionary (comma-separated words)",
                classes="settings-label",
            )
            yield Input(
                placeholder="e.g. textchat, myproject, handle",
                id="spellcheck_dictionary",
            )
            yield Button("Save spell check", id="save-spellcheck")
            yield Label("Logging", classes="settings-title")
            yield Label(
                "Save plain-text channel and private message logs per network.",
                classes="settings-help",
            )
            yield Checkbox("Enable chat logging", True, id="logging_enabled")
            yield Label("Log directory", classes="settings-label")
            with Horizontal(id="logging-directory-row"):
                yield Input(
                    value=str(default_log_directory()),
                    id="logging_directory",
                )
                yield Button("Browse…", id="browse-log-dir")
            yield Button("Save logging", id="save-logging")
            yield Label("Scrollback", classes="settings-title")
            yield Label(
                "Maximum number of messages kept per open tab "
                f"({MIN_SCROLLBACK_LIMIT}–{MAX_SCROLLBACK_LIMIT}).",
                classes="settings-help",
            )
            yield Label("Max messages per tab", classes="settings-label")
            yield Input(
                value=str(DEFAULT_SCROLLBACK_LIMIT),
                type="integer",
                id="scrollback_limit",
            )
            yield Button("Save scrollback", id="save-scrollback")
            yield Label("Notifications", classes="settings-title")
            yield Label(
                "Control desktop alerts, terminal bell fallback, and extra highlight words.",
                classes="settings-help",
            )
            yield Checkbox(
                "Enable desktop notifications",
                True,
                id="desktop_notifications",
            )
            yield Checkbox(
                "Ring terminal bell on highlight or PM",
                False,
                id="bell_on_highlight",
            )
            yield Label(
                "Custom highlight keywords (comma-separated)", classes="settings-label"
            )
            yield Input(
                placeholder="e.g. deploy, incident, ops",
                id="highlight_words",
            )
            yield Button("Save notifications", id="save-notifications")
            yield Label("Chat behavior", classes="settings-title")
            yield Checkbox(
                "Hide join, part, quit, and nick changes",
                False,
                id="hide_join_part_quit",
            )
            yield Label("Timestamp format", classes="settings-label")
            yield Select(
                [
                    ("24-hour (HH:MM)", "%H:%M"),
                    ("24-hour with seconds (HH:MM:SS)", "%H:%M:%S"),
                    ("12-hour (HH:MM AM/PM)", "%I:%M %p"),
                ],
                value=DEFAULT_TIMESTAMP_FORMAT,
                allow_blank=False,
                id="timestamp_format",
            )
            yield Label(
                f"Log backfill lines on channel join (0–{MAX_BACKFILL_LINES}, 0 disables)",
                classes="settings-label",
            )
            yield Input(value="0", type="integer", id="log_backfill_lines")
            yield Button("Save chat behavior", id="save-chat-behavior")
        yield Footer()

    async def on_mount(self):
        await create_table()
        await self._load_appearance_settings()
        await self._load_spellcheck_settings()
        await self._load_logging_settings()
        await self._load_scrollback_settings()
        await self._load_notification_settings()
        await self._load_chat_behavior_settings()
        active_server = await self.channel_ops.get_server_info()
        await self._refresh_server_selector(
            active_server.id if active_server is not None else None
        )
        if active_server is not None:
            await self._load_server(active_server)
        else:
            self._clear_form()

    async def _refresh_server_selector(self, selected_server_id=None):
        servers = await self.channel_ops.get_servers()
        selector = self.query_one("#server-selector", Select)
        self._loading_profile = True
        selector.set_options(
            [
                (
                    f"{server.profile_name} — {server.connection_address}",
                    server.id,
                )
                for server in servers
            ]
        )
        if selected_server_id is not None:
            selector.value = selected_server_id
        self._loading_profile = False

    async def _load_spellcheck_settings(self):
        settings = await self.channel_ops.get_spellcheck_settings()
        dictionary = await self.channel_ops.get_spellcheck_dictionary()
        self.query_one("#spellcheck_enabled", Checkbox).value = settings["enabled"]
        self.query_one("#spellcheck_delay_ms", Input).value = str(settings["delay_ms"])
        self.query_one("#spellcheck_suggestion_limit", Input).value = str(
            settings["suggestion_limit"]
        )
        self.query_one("#spellcheck_dictionary", Input).value = ", ".join(dictionary)

    async def _load_appearance_settings(self):
        color = await self.channel_ops.get_sidebar_color()
        sort_by_role = await self.channel_ops.get_sort_users_by_role()
        self.query_one("#sidebar_color", Input).value = color
        self.query_one("#sort_users_by_role", Checkbox).value = sort_by_role

    async def _save_appearance_settings(self):
        color = self.query_one("#sidebar_color", Input).value.strip()
        if not color:
            self.notify("Sidebar color cannot be empty.")
            return None
        try:
            Color.parse(color)
        except ColorParseError:
            self.notify("Use a CSS color name or hex value, such as green or #00aa00.")
            return None

        sort_by_role = self.query_one("#sort_users_by_role", Checkbox).value
        color = await self.channel_ops.save_sidebar_color(color)
        sort_by_role = await self.channel_ops.save_sort_users_by_role(sort_by_role)
        self.app.sidebar_color = color
        self.app.sort_users_by_role = sort_by_role
        self.app.apply_sidebar_color()
        apply_sorting = getattr(self.app, "apply_user_list_sorting", None)
        if callable(apply_sorting):
            apply_sorting()
        return color

    async def _save_spellcheck_settings(self):
        enabled = self.query_one("#spellcheck_enabled", Checkbox).value
        delay_value = self.query_one("#spellcheck_delay_ms", Input).value
        limit_value = self.query_one("#spellcheck_suggestion_limit", Input).value
        try:
            delay_ms = int(delay_value)
            suggestion_limit = int(limit_value)
        except ValueError:
            self.notify("Spellcheck delay and suggestion count must be numbers.")
            return None
        if not 100 <= delay_ms <= 5000:
            self.notify("Spellcheck delay must be between 100 and 5000 milliseconds.")
            return None
        if not 1 <= suggestion_limit <= 10:
            self.notify("Spellcheck suggestions must be between 1 and 10.")
            return None

        raw_words = self.query_one("#spellcheck_dictionary", Input).value
        words = [item.strip() for item in raw_words.split(",") if item.strip()]
        settings = await self.channel_ops.save_spellcheck_settings(
            enabled,
            delay_ms,
            suggestion_limit,
        )
        dictionary = await self.channel_ops.save_spellcheck_dictionary(words)
        self.app.spellcheck_settings = settings
        self.app.spellcheck_dictionary = dictionary
        return settings

    async def _load_logging_settings(self):
        settings = await self.channel_ops.get_logging_settings()
        self.query_one("#logging_enabled", Checkbox).value = settings["enabled"]
        self.query_one("#logging_directory", Input).value = settings["directory"]

    async def _save_logging_settings(self):
        enabled = self.query_one("#logging_enabled", Checkbox).value
        directory = self.query_one("#logging_directory", Input).value.strip()
        if not directory:
            self.notify("Log directory cannot be empty.")
            return None

        settings = await self.channel_ops.save_logging_settings(enabled, directory)
        self.app.logging_settings = settings
        self.app.apply_logging_settings()
        return settings

    async def _load_scrollback_settings(self):
        limit = await self.channel_ops.get_scrollback_limit()
        self.query_one("#scrollback_limit", Input).value = str(limit)

    async def _save_scrollback_settings(self):
        raw_limit = self.query_one("#scrollback_limit", Input).value
        try:
            limit = int(raw_limit)
        except ValueError:
            self.notify("Scrollback limit must be a number.")
            return None
        if not MIN_SCROLLBACK_LIMIT <= limit <= MAX_SCROLLBACK_LIMIT:
            self.notify(
                "Scrollback limit must be between "
                f"{MIN_SCROLLBACK_LIMIT} and {MAX_SCROLLBACK_LIMIT}."
            )
            return None

        limit = await self.channel_ops.save_scrollback_limit(limit)
        self.app.MAX_SCROLLBACK_MESSAGES = limit
        apply_limit = getattr(self.app, "apply_scrollback_limit", None)
        if callable(apply_limit):
            apply_limit()
        return limit

    async def _load_notification_settings(self):
        settings = await self.channel_ops.get_notification_settings()
        self.query_one("#desktop_notifications", Checkbox).value = bool(
            settings["desktop_enabled"]
        )
        self.query_one("#bell_on_highlight", Checkbox).value = bool(
            settings["bell_enabled"]
        )
        self.query_one("#highlight_words", Input).value = ", ".join(
            settings["highlight_words"]
        )

    async def _save_notification_settings(self):
        desktop_enabled = self.query_one("#desktop_notifications", Checkbox).value
        bell_enabled = self.query_one("#bell_on_highlight", Checkbox).value
        raw_words = self.query_one("#highlight_words", Input).value
        words = [item.strip() for item in raw_words.split(",") if item.strip()]
        settings = await self.channel_ops.save_notification_settings(
            desktop_enabled,
            bell_enabled,
            words,
        )
        self.app.notification_settings = settings
        return settings

    async def _load_chat_behavior_settings(self):
        settings = await self.channel_ops.get_chat_behavior_settings()
        self.query_one("#hide_join_part_quit", Checkbox).value = bool(
            settings["hide_join_part_quit"]
        )
        self.query_one("#timestamp_format", Select).value = settings["timestamp_format"]
        self.query_one("#log_backfill_lines", Input).value = str(
            settings["log_backfill_lines"]
        )

    async def _save_chat_behavior_settings(self):
        hide_jpq = self.query_one("#hide_join_part_quit", Checkbox).value
        fmt = self.query_one("#timestamp_format", Select).value
        if fmt is Select.NULL or not isinstance(fmt, str):
            fmt = DEFAULT_TIMESTAMP_FORMAT
        raw_backfill = self.query_one("#log_backfill_lines", Input).value
        try:
            backfill = int(raw_backfill)
        except ValueError:
            self.notify("Backfill line count must be a number.")
            return None
        if not 0 <= backfill <= MAX_BACKFILL_LINES:
            self.notify(
                f"Backfill line count must be between 0 and {MAX_BACKFILL_LINES}."
            )
            return None

        settings = await self.channel_ops.save_chat_behavior_settings(
            hide_jpq,
            fmt,
            backfill,
        )
        self.app.chat_behavior_settings = settings
        return settings

    async def _load_server(self, server):
        self._loading_profile = True
        self.selected_server_id = server.id
        self.query_one("#profile_name", Input).value = server.profile_name or ""
        self.query_one(ServerAddress).value = server.connection_address
        self.query_one(ServerPort).value = str(server.port)
        self.query_one(Nickname).value = server.nickname
        self.query_one(Channels).value = ", ".join(await load_channels(server.id))
        self.query_one(Password).value = server.password or ""
        self.query_one("#znc_username", Input).value = server.znc_username or ""
        self.query_one("#znc_network", Input).value = server.znc_network or ""
        self.query_one("#use_tls", Checkbox).value = bool(server.use_tls)
        verify_tls = getattr(server, "verify_tls", True)
        self.query_one("#verify_tls", Checkbox).value = (
            True if verify_tls is None else bool(verify_tls)
        )
        self.query_one("#sasl_login", Checkbox).value = bool(server.sasl_login)
        self.query_one("#delete-server", Button).disabled = False
        self._loading_profile = False

    def _clear_form(self):
        self._loading_profile = True
        self.selected_server_id = None
        self.query_one("#profile_name", Input).value = ""
        self.query_one(ServerAddress).value = ""
        self.query_one(ServerPort).value = "6697"
        self.query_one(Nickname).value = ""
        self.query_one(Channels).value = ""
        self.query_one(Password).value = ""
        self.query_one("#znc_username", Input).value = ""
        self.query_one("#znc_network", Input).value = ""
        self.query_one("#use_tls", Checkbox).value = False
        self.query_one("#verify_tls", Checkbox).value = True
        self.query_one("#sasl_login", Checkbox).value = False
        self.query_one("#delete-server", Button).disabled = True
        self._loading_profile = False

    @on(Select.Changed, "#server-selector")
    async def select_server(self, event: Select.Changed) -> None:
        if self._loading_profile or event.value == Select.NULL:
            return
        server = await self.channel_ops.get_server_info(event.value)
        if server is not None:
            await self._load_server(server)

    async def _save_server(self):
        profile_name = self.query_one("#profile_name", Input).value.strip()
        server_address = self.query_one(ServerAddress).value.strip()
        server_port = self.query_one(ServerPort).value.strip()
        nickname = self.query_one(Nickname).value.strip()
        channels = self.query_one(Channels).value.split(",")
        password = self.query_one(Password).value
        znc_username = self.query_one("#znc_username", Input).value or None
        znc_network = self.query_one("#znc_network", Input).value or None
        use_tls = self.query_one("#use_tls", Checkbox).value
        verify_tls = self.query_one("#verify_tls", Checkbox).value
        sasl_login = self.query_one("#sasl_login", Checkbox).value
        if not server_address or not server_port or not nickname:
            self.notify("Server, port, and nickname are required.")
            return None
        try:
            port = int(server_port)
        except ValueError:
            self.notify("Port must be a number.")
            return None
        if not 1 <= port <= 65535:
            self.notify("Port must be between 1 and 65535.")
            return None
        try:
            server = await self.channel_ops.save_server(
                profile_name or server_address,
                server_address,
                port,
                nickname,
                password,
                sasl_login,
                znc_username,
                znc_network,
                use_tls,
                self.selected_server_id,
                verify_tls=verify_tls,
            )
            await self.channel_ops.replace_channels(server.id, channels)
        except IntegrityError:
            self.notify("A saved server already uses that address. Edit it instead.")
            return None
        self.selected_server_id = server.id
        await self._refresh_server_selector(server.id)
        self.query_one("#delete-server", Button).disabled = False
        return server

    async def _delete_selected_server(self) -> None:
        """Delete the currently selected saved profile and refresh the selector."""
        server_id = self.selected_server_id
        if server_id is None:
            self.notify("Select a saved server to delete.")
            return

        server = await self.channel_ops.get_server_info(server_id)
        deleted = await self.channel_ops.delete_server(server_id)
        if not deleted:
            self.notify("That server profile no longer exists.")
            return

        disconnect = getattr(self.app, "disconnect_deleted_server", None)
        if callable(disconnect):
            await disconnect(server_id)

        next_server = await self.channel_ops.get_server_info()
        await self._refresh_server_selector(
            next_server.id if next_server is not None else None
        )
        if next_server is not None:
            await self._load_server(next_server)
        else:
            self._loading_profile = True
            self.query_one("#server-selector", Select).value = Select.NULL
            self._loading_profile = False
            self._clear_form()

        label = server.profile_name if server is not None else "server profile"
        self.notify(f"Deleted {label}.")

    def _browse_logging_directory(self) -> None:
        current_dir = self.query_one("#logging_directory", Input).value.strip()

        async def handle_directory(selected: str | None) -> None:
            if selected is None:
                return
            self.query_one("#logging_directory", Input).value = selected
            settings = await self._save_logging_settings()
            if settings is not None:
                self.notify(f"Log directory set to {settings['directory']}.")

        self.app.push_screen(
            DirectoryPickerScreen(current_dir),
            handle_directory,
        )

    async def on_button_pressed(self, event: Button.Pressed):
        save_sections = {
            "save-appearance": (
                self._save_appearance_settings,
                "Appearance settings saved.",
            ),
            "save-spellcheck": (
                self._save_spellcheck_settings,
                "Spellcheck settings saved.",
            ),
            "save-logging": (self._save_logging_settings, "Logging settings saved."),
            "save-scrollback": (
                self._save_scrollback_settings,
                "Scrollback limit saved.",
            ),
            "save-notifications": (
                self._save_notification_settings,
                "Notification settings saved.",
            ),
            "save-chat-behavior": (
                self._save_chat_behavior_settings,
                "Chat behavior settings saved.",
            ),
        }
        if event.button.id in save_sections:
            saver, confirmation = save_sections[event.button.id]
            if await saver() is not None:
                self.notify(confirmation)
            return
        if event.button.id == "view-shortcuts":
            self.app.push_screen(KeyboardShortcutsScreen())
            return
        if event.button.id == "view-commands":
            self.app.push_screen(SlashCommandsScreen())
            return
        if event.button.id == "browse-log-dir":
            self._browse_logging_directory()
            return
        if event.button.id == "new-server":
            self.query_one("#server-selector", Select).value = Select.NULL
            self._clear_form()
            return
        if event.button.id == "delete-server":
            await self._delete_selected_server()
            return
        server = await self._save_server()
        if server is None:
            return
        if event.button.id == "save":
            self.notify(f"Saved {server.profile_name}.")
            return
        if self.app.current_mode != "settings":
            # Dismissal changes the screen stack immediately, but its visual
            # cleanup completes after this handler. Reconnect afterwards so
            # it always targets the visible IRC screen.
            self.dismiss()
            self.app.call_after_refresh(
                self.app.connect_saved_server,
                server.id,
            )
            return
        await self.app.connect_saved_server(server.id)

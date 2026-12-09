import asyncio
import sys

from textchat.client import IRCApp
from textchat.screens.irc import IRCScreen
from textchat.screens.networks import NetworkPickerScreen
from textchat.screens.settings import SettingsScreen
from textchat.utils.channels import load_channels
from textchat.widgets.channeltree import ChannelTree
from textchat.widgets.input import ChatInput
from textchat.widgets.usertree import UserTree
from textual.css.query import NoMatches
from textual.widgets import Button
from textual.widgets import TabbedContent
from textual.widgets import TabPane
from textual.widgets._content_switcher import ContentSwitcher


def _ircchat_attr(name: str, fallback):
    """Resolve an attribute via textchat.ircchat so test patches apply."""
    mod = sys.modules.get("textchat.ircchat")
    return getattr(mod, name, fallback)


class ConnectionLifecycleMixin:
    """Server connection, disconnect/reconnect state, and profile switching."""

    def _stop_irc_client(self) -> None:
        """Disconnect and stop the active IRC client if one exists."""
        stop = getattr(getattr(self, "irc_client", None), "stop", None)
        if callable(stop):
            stop()

    def _make_irc_client(self, server, channels):
        client_cls = _ircchat_attr("IRCApp", IRCApp)
        return client_cls(
            self,
            server_list=[(server.connection_address, server.port)],
            nickname=server.nickname,
            realname=server.nickname,
            ident_password=server.password,
            znc_username=server.znc_username,
            znc_network=server.znc_network,
            use_tls=server.use_tls,
            verify_tls=bool(getattr(server, "verify_tls", True)),
            channels=channels,
            sasl_login=server.sasl_login,
        )

    async def show_network_picker(self) -> None:
        """Ask which saved server to join when more than one exists."""
        servers = await self.channel_ops.get_servers()
        if not servers:
            self.switch_mode("settings")
            return

        if len(servers) == 1:
            await self.connect_saved_server(servers[0].id)
            return

        def connect_selected(selection: int | str) -> None:
            if selection == "settings":
                self.action_open_settings()
            elif isinstance(selection, int):
                self.call_after_refresh(self.connect_saved_server, selection)

        self.push_screen(NetworkPickerScreen(servers), connect_selected)

    async def disconnect_deleted_server(self, server_id: int) -> None:
        """Tear down active connection state if the deleted profile was active."""
        if self.active_server_id != server_id:
            return
        self.active_server_id = None
        self.connection_lost = False
        self._reconnecting = False
        self._reconnect_pending = False
        await asyncio.to_thread(self._stop_irc_client)
        self.irc_client = None
        self._set_disconnected_ui(False)
        await self._reset_connection_view()

    async def action_return_home(self) -> None:
        """Return from settings without replacing an active IRC connection."""
        if getattr(self, "irc_client", None) is not None:
            if self.current_mode == "settings":
                self.switch_mode("irc")
            elif isinstance(self.screen, SettingsScreen) and len(self.screen_stack) > 1:
                await self.pop_screen()
            return

        if self.current_mode == "settings":
            self.switch_mode("irc")
        elif isinstance(self.screen, SettingsScreen):
            await self.pop_screen()
        await self.show_network_picker()

    def _set_disconnected_ui(
        self, disconnected: bool, *, connecting: bool = False
    ) -> None:
        """Show or clear disconnected indicators on tabs, input box, and button."""
        self._refresh_all_tab_labels()
        try:
            irc_screen = self.get_screen("irc", IRCScreen)
            chat_input = irc_screen.query_one("#chat-input", ChatInput)
            reconnect_button = irc_screen.query_one("#reconnect-button", Button)
        except NoMatches:
            self._refresh_active_topic_bar()
            return

        if disconnected:
            chat_input.add_class("disconnected")
            chat_input.border_title = "Disconnected"
            chat_input.placeholder = (
                "Reconnecting…"
                if connecting
                else "Disconnected — click Reconnect to rejoin"
            )
            reconnect_button.add_class("visible")
            reconnect_button.label = "Reconnecting…" if connecting else "Reconnect"
            reconnect_button.disabled = connecting
        else:
            chat_input.remove_class("disconnected")
            chat_input.border_title = None
            chat_input.placeholder = ""
            reconnect_button.remove_class("visible")
            reconnect_button.label = "Reconnect"
            reconnect_button.disabled = False
        self._refresh_active_topic_bar()

    def _append_status_to_open_tabs(self, message: str) -> None:
        """Append an informational status line to every open conversation tab."""
        try:
            tabbed_content = self.get_screen("irc", IRCScreen).query_one(TabbedContent)
            switcher = tabbed_content.get_child_by_type(ContentSwitcher)
        except NoMatches:
            return

        now = self.format_timestamp()
        for pane in switcher.children:
            if isinstance(pane, TabPane) and pane.name:
                self._append_message(
                    pane,
                    self._message_label(f"{now} {message}", classes="italics"),
                )

    async def reconnect_current_server(self) -> None:
        """Reconnect to the active profile without clearing existing tabs."""
        if self.active_server_id is None:
            self.notify("No server selected to reconnect.")
            return
        if getattr(self, "_reconnecting", False):
            return

        self._reconnecting = True
        self.connection_lost = True
        self._set_disconnected_ui(True, connecting=True)
        await self.connect_saved_server(self.active_server_id, preserve_tabs=True)

    async def disconnect_current_server(self, reason: str = "") -> None:
        """Disconnect cleanly while keeping the profile and open tabs intact."""
        client = getattr(self, "irc_client", None)
        if client is None:
            self.notify("Already disconnected.")
            return

        connection = getattr(client, "connection", None)
        if reason and connection is not None:
            is_connected = getattr(connection, "is_connected", None)
            if callable(is_connected) and is_connected():
                quit_fn = getattr(connection, "quit", None)
                if callable(quit_fn):
                    try:
                        quit_fn(reason)
                    except Exception:
                        pass

        self._reconnecting = False
        self._reconnect_pending = False
        await asyncio.to_thread(self._stop_irc_client)
        self.irc_client = None
        self.connection_lost = True
        self._set_disconnected_ui(True, connecting=False)
        status = f"* Disconnected ({reason})" if reason else "* Disconnected"
        self._append_status_to_open_tabs(status)

    def _request_reconnect(self, message: str) -> bool:
        """Handle a send-time disconnect by marking disconnected and reconnecting."""
        if (
            self._reconnect_pending
            or self.active_server_id is None
            or getattr(self, "irc_client", None) is None
        ):
            return False

        self._reconnect_pending = True
        self.connection_lost = True
        self._set_disconnected_ui(True, connecting=True)
        self.notify(message, title="Textchat")
        self.reconnect_after_send_failure(self.active_server_id)
        return True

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
        self.away_users.clear()
        self.user_accounts.clear()
        self.node_list.clear()
        self.selected_sidebar_channel = None
        self.unread_tabs.clear()
        self.unread_counts.clear()
        self.notification_counts.clear()
        self.channel_list = None
        self.update_topic_bar(None)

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

    async def connect_saved_server(
        self, server_id, *, preserve_tabs: bool = False
    ) -> None:
        """Make one saved profile active and connect/reconnect the IRC client."""
        server = await self.channel_ops.get_server_info(server_id)
        if server is None:
            self._reconnecting = False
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

        if not preserve_tabs:
            self.connection_lost = False
            self._reconnecting = False
            self._set_disconnected_ui(False)
            await self._reset_connection_view()
        await self._ensure_server_status_tab()
        loader = _ircchat_attr("load_channels", load_channels)
        channels = await loader(server.id)
        for channel in channels:
            await self._ensure_channel_tab(channel)

        self.irc_client = self._make_irc_client(server, channels)
        self.irc_client.start_event_loop()

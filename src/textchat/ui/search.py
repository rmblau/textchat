from textchat.screens.irc import IRCScreen
from textchat.widgets.chatmessage import ChatMessage
from textchat.widgets.input import ChatInput
from textual.css.query import NoMatches
from textual.widgets import Input
from textual.widgets import Static
from textual.widgets import TabbedContent


class ChannelSearchMixin:
    """In-channel search bar highlighting, navigation, and keyboard actions."""

    def _is_search_open(self) -> bool:
        try:
            search_bar = self.get_screen("irc", IRCScreen).query_one("#search-bar")
        except NoMatches:
            return False
        return search_bar.has_class("visible")

    def _clear_search_highlights(self) -> None:
        try:
            irc_screen = self.get_screen("irc", IRCScreen)
        except NoMatches:
            return
        for widget in irc_screen.query(".search-match, .search-current"):
            widget.remove_class("search-match")
            widget.remove_class("search-current")
        self._search_matches = []
        self._search_index = -1

    def _update_search_selection(self, index: int | None) -> None:
        try:
            irc_screen = self.get_screen("irc", IRCScreen)
            status = irc_screen.query_one("#search-status", Static)
            tabbed = irc_screen.query_one(TabbedContent)
            query = irc_screen.query_one("#search-input", Input).value.strip()
        except NoMatches:
            return

        for widget in self._search_matches:
            widget.remove_class("search-current")

        if not self._search_matches:
            self._search_index = -1
            status.update("No matches" if query else "")
            return

        self._search_index = index % len(self._search_matches)
        current = self._search_matches[self._search_index]
        current.add_class("search-current")
        status.update(f"{self._search_index + 1} of {len(self._search_matches)}")
        current.call_after_refresh(
            tabbed.scroll_to_widget,
            current,
            animate=False,
            center=True,
        )

    def _run_channel_search(self, query: str, *, jump_to_latest: bool = True) -> None:
        """Highlight matching messages in the active tab and jump to a match."""
        self._clear_search_highlights()
        needle = query.strip().casefold()
        try:
            irc_screen = self.get_screen("irc", IRCScreen)
            tabbed = irc_screen.query_one(TabbedContent)
            status = irc_screen.query_one("#search-status", Static)
        except NoMatches:
            return

        active_pane = tabbed.active_pane
        if not needle or active_pane is None:
            status.update("")
            return

        matches = [
            widget
            for widget in active_pane.query(ChatMessage)
            if needle in str(widget.content).casefold()
        ]
        for widget in matches:
            widget.add_class("search-match")

        self._search_matches = matches
        if not matches:
            self._update_search_selection(None)
            return

        initial_index = len(matches) - 1 if jump_to_latest else 0
        self._update_search_selection(initial_index)

    def _prune_search_matches(self, pruned_widgets) -> None:
        """Drop pruned scrollback widgets from active search state."""
        if not self._search_matches:
            return
        pruned_ids = {id(widget) for widget in pruned_widgets}
        if not any(id(widget) in pruned_ids for widget in self._search_matches):
            return
        self._search_matches = [
            widget for widget in self._search_matches if id(widget) not in pruned_ids
        ]
        if self._search_matches:
            self._update_search_selection(
                min(self._search_index, len(self._search_matches) - 1)
            )
        else:
            self._update_search_selection(None)

    def _step_channel_search(self, step: int) -> None:
        if not self._search_matches:
            return
        self._update_search_selection(self._search_index + step)

    def action_open_search(self) -> None:
        """Show and focus the in-channel message search bar."""
        try:
            irc_screen = self.get_screen("irc", IRCScreen)
            if self.screen is not irc_screen:
                return
            search_bar = irc_screen.query_one("#search-bar")
            search_input = irc_screen.query_one("#search-input", Input)
        except NoMatches:
            return

        search_bar.add_class("visible")
        search_input.focus()
        if search_input.value:
            search_input.action_select_all()
            self._run_channel_search(search_input.value, jump_to_latest=True)

    def action_close_search(self) -> None:
        """Hide the search bar, clear highlights, and focus the chat input."""
        try:
            irc_screen = self.get_screen("irc", IRCScreen)
            if self.screen is not irc_screen:
                return
            search_bar = irc_screen.query_one("#search-bar")
            if not search_bar.has_class("visible"):
                return
            search_bar.remove_class("visible")
            irc_screen.query_one("#search-status", Static).update("")
            chat_input = irc_screen.query_one("#chat-input", ChatInput)
        except NoMatches:
            return

        self._clear_search_highlights()
        chat_input.focus()

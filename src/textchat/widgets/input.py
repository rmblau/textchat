import re

from textchat.utils.irc_message import strip_status_prefixes
from textchat.utils.spellcheck import DEFAULT_IRC_IGNORED_WORDS
from textchat.utils.spellcheck import DEFAULT_SPELLCHECK_DELAY_MS
from textchat.utils.spellcheck import DEFAULT_SPELLCHECK_ENABLED
from textchat.utils.spellcheck import DEFAULT_SPELLCHECK_SUGGESTION_LIMIT
from textchat.utils.spellcheck import should_skip_spellcheck
from textchat.utils.spellcheck import SpellcheckHighlighter
from textchat.utils.spellcheck import WORD_PATTERN
from textual import events
from textual import on
from textual.binding import Binding
from textual.widgets import Input


class ChatInput(Input):
    MAX_HISTORY = 200
    BINDINGS = [
        Binding("f2", "correct_word", "Correct spelling"),
        Binding("f3", "ignore_word", "Learn word"),
        Binding("up", "history_previous", "Previous history", show=False),
        Binding("down", "history_next", "Next history", show=False),
        Binding("ctrl+shift+c", "copy", "Copy selected text", show=False),
        Binding("super+x", "cut", "Cut selected text", show=False),
        Binding(
            "super+v,ctrl+shift+v",
            "paste",
            "Paste text from the clipboard",
            show=False,
        ),
    ]

    def __init__(self, *args, **kwargs) -> None:
        self._spellcheck_ready = True
        self._spellcheck_timer = None
        self._spellcheck_suggestion_state = None
        self._history: list[str] = []
        self._history_index: int | None = None
        self._history_draft = ""
        self._pending_history_changes = 0
        self._keep_spellcheck_ready = False
        kwargs.setdefault(
            "highlighter",
            SpellcheckHighlighter(self._ignored_words, self._spellcheck_is_ready),
        )
        super().__init__(*args, **kwargs)

    def _spellcheck_settings(self) -> dict[str, int | bool]:
        """Get the current global spellcheck preferences with safe defaults."""
        defaults: dict[str, int | bool] = {
            "enabled": DEFAULT_SPELLCHECK_ENABLED,
            "delay_ms": DEFAULT_SPELLCHECK_DELAY_MS,
            "suggestion_limit": DEFAULT_SPELLCHECK_SUGGESTION_LIMIT,
        }
        try:
            settings = getattr(self.app, "spellcheck_settings", None)
        except Exception:
            settings = None
        return defaults if settings is None else defaults | settings

    def _spellcheck_is_ready(self) -> bool:
        return bool(self._spellcheck_settings()["enabled"] and self._spellcheck_ready)

    def _finish_spellcheck_delay(self) -> None:
        self._spellcheck_ready = True
        self.refresh()

    @on(Input.Changed)
    def debounce_spellcheck(self, event: Input.Changed) -> None:
        """Wait until typing pauses before asking a spell checker for results."""
        if event.input is not self:
            return

        if self._pending_history_changes > 0:
            self._pending_history_changes -= 1
        elif self._history_index is not None:
            self._history_index = None
            self._history_draft = ""

        if self._keep_spellcheck_ready:
            self._keep_spellcheck_ready = False
            self._spellcheck_ready = True
            self.refresh()
            return

        self._spellcheck_ready = False
        if self._spellcheck_timer is not None:
            self._spellcheck_timer.stop()

        settings = self._spellcheck_settings()
        if settings["enabled"]:
            delay_seconds = int(settings["delay_ms"]) / 1000
            self._spellcheck_timer = self.set_timer(
                delay_seconds,
                self._finish_spellcheck_delay,
            )
        self.refresh()

    def _ignored_words(self) -> set[str]:
        """Return IRC words which should not be treated as spelling errors."""
        ignored = set(DEFAULT_IRC_IGNORED_WORDS)
        app = getattr(self, "app", None)
        if app is None:
            return ignored

        for users in getattr(app, "channel_users", {}).values():
            ignored.update(strip_status_prefixes(user) for user in users)
        nickname = getattr(getattr(app, "irc_client", None), "nickname", None)
        if nickname:
            ignored.add(nickname)
        for word in getattr(app, "spellcheck_dictionary", ()) or ():
            if isinstance(word, str) and word.strip():
                ignored.add(word.strip())
        return ignored

    def _word_match_at_or_before_cursor(self) -> re.Match[str] | None:
        """Return the word spanning the cursor, or the nearest preceding word."""
        cursor = self.cursor_position
        preceding: re.Match[str] | None = None
        for match in WORD_PATTERN.finditer(self.value):
            start, end = match.span()
            if start <= cursor <= end:
                return match
            if end < cursor:
                preceding = match
        return preceding

    def action_correct_word(self) -> None:
        """Replace the word at or before the cursor with the best suggestion."""
        if not self._spellcheck_settings()["enabled"]:
            return
        highlighter = self.highlighter
        if not isinstance(highlighter, SpellcheckHighlighter):
            return

        state = self._spellcheck_suggestion_state
        if state is not None and self.value == (
            state["before"] + state["candidates"][state["index"]] + state["after"]
        ):
            state["index"] = (state["index"] + 1) % len(state["candidates"])
            correction = state["candidates"][state["index"]]
            self._keep_spellcheck_ready = True
            self.value = state["before"] + correction + state["after"]
            self.cursor_position = len(state["before"]) + len(correction)
            self._spellcheck_ready = True
            self.refresh()
            self.notify(
                f"Suggestion {state['index'] + 1}/{len(state['candidates'])}: {correction}",
                title="Spell check",
            )
            return

        match = self._word_match_at_or_before_cursor()
        if match is None:
            return

        start, end = match.span()
        word = match.group()
        ignored = {item.casefold() for item in self._ignored_words()}
        if should_skip_spellcheck(self.value, start, end, word, ignored):
            return

        limit = int(self._spellcheck_settings()["suggestion_limit"])
        candidates = highlighter.suggestions(word, limit)
        if not candidates:
            self.notify(f"No spelling suggestions for '{word}'.", title="Spell check")
            return

        candidates = [
            self._match_word_case(word, candidate) for candidate in candidates
        ]
        correction = candidates[0]

        before = self.value[:start]
        after = self.value[end:]
        self._keep_spellcheck_ready = True
        self.value = before + correction + after
        self.cursor_position = start + len(correction)
        self.nick_completion = None
        self._spellcheck_ready = True
        self.refresh()
        self._spellcheck_suggestion_state = {
            "before": before,
            "after": after,
            "candidates": candidates,
            "index": 0,
        }
        self.notify(
            f"Suggestion 1/{len(candidates)}: {correction}",
            title="Spell check",
        )

    async def action_ignore_word(self) -> None:
        """Add the word at or before the cursor to the personal dictionary."""
        if not self._spellcheck_settings()["enabled"]:
            return
        match = self._word_match_at_or_before_cursor()
        if match is None:
            return
        start, end = match.span()
        word = match.group()
        ignored = {item.casefold() for item in self._ignored_words()}
        if should_skip_spellcheck(self.value, start, end, word, ignored):
            return

        adder = getattr(self.app, "add_spellcheck_word", None)
        if callable(adder):
            await adder(word)
        else:
            current = list(getattr(self.app, "spellcheck_dictionary", []) or [])
            current.append(word)
            self.app.spellcheck_dictionary = current

        self._spellcheck_ready = True
        self.refresh()
        self.notify(f"Added '{word}' to personal dictionary.", title="Spell check")

    @staticmethod
    def _match_word_case(word: str, correction: str) -> str:
        if word.isupper():
            return correction.upper()
        if word.istitle():
            return correction.capitalize()
        return correction

    @staticmethod
    def _sanitize_pasted_text(text: str) -> str:
        """Collapse line breaks so pasted text stays valid in a single-line IRC input."""
        return re.sub(r"[\r\n]+", " ", text.strip("\r\n"))

    def _paste_text(self, text: str) -> None:
        """Sanitize and insert pasted text at the current cursor or selection."""
        pasted = self._sanitize_pasted_text(text)
        if not pasted:
            return
        start, end = self.selection
        self.replace(pasted, start, end)

    def action_paste(self) -> None:
        """Paste single-line sanitized text from the clipboard."""
        self._paste_text(self.app.clipboard)

    def _on_paste(self, event: events.Paste) -> None:
        """Insert pasted text without dropping content after the first newline."""
        self._paste_text(event.text)
        event.prevent_default()
        event.stop()

    def record_history(self, entry: str) -> None:
        """Record a submitted message or command and exit history navigation."""
        if entry and (not self._history or self._history[-1] != entry):
            self._history.append(entry)
            if len(self._history) > self.MAX_HISTORY:
                del self._history[: len(self._history) - self.MAX_HISTORY]
        self.reset_history_navigation()

    def reset_history_navigation(self) -> None:
        """Clear active history browsing state without modifying current text."""
        self._history_index = None
        self._history_draft = ""

    def _apply_history_value(self, value: str) -> None:
        if self.value != value:
            self._pending_history_changes += 1
            self.value = value
        self.cursor_position = len(value)
        self.nick_completion = None

    def action_history_previous(self) -> None:
        """Recall the previous submitted message or command."""
        if not self._history:
            return

        if self._history_index is None:
            self._history_draft = self.value
            self._history_index = len(self._history) - 1
        elif self._history_index > 0:
            self._history_index -= 1

        self._apply_history_value(self._history[self._history_index])

    def action_history_next(self) -> None:
        """Move forward in input history, restoring any stashed draft at the end."""
        if self._history_index is None:
            return

        if self._history_index < len(self._history) - 1:
            self._history_index += 1
            self._apply_history_value(self._history[self._history_index])
            return

        draft = self._history_draft
        self.reset_history_navigation()
        self._apply_history_value(draft)

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "tab" and self.app.complete_nickname(self):
            event.prevent_default()
            event.stop()
            return

        await super()._on_key(event)

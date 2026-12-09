import re
import sys
from collections.abc import Callable
from ctypes import cdll
from ctypes import util
from functools import lru_cache

from rich.highlighter import Highlighter
from rich.text import Text


WORD_PATTERN = re.compile(r"[^\W\d_][\w'’-]*", re.UNICODE)
URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)
NON_PROSE_SPAN_PATTERN = re.compile(
    r"(?:"
    r"https?://\S+"
    r"|\S+@\S+\.\S+"
    r"|(?<![A-Za-z0-9_])(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?"
    r"|(?<!\w)(?:~?/[A-Za-z0-9._-]+)+"
    r")",
    re.IGNORECASE,
)
_CAMEL_CASE_PATTERN = re.compile(r"[a-z][A-Z]")
IRC_PREFIXES = "#&!+@"
DEFAULT_SPELLCHECK_ENABLED = True
DEFAULT_SPELLCHECK_DELAY_MS = 500
DEFAULT_SPELLCHECK_SUGGESTION_LIMIT = 3
DEFAULT_IRC_IGNORED_WORDS = frozenset(
    {
        "afk",
        "banlist",
        "brb",
        "btw",
        "chanserv",
        "ctcp",
        "deop",
        "dm",
        "dms",
        "fyi",
        "hostname",
        "hostmask",
        "idk",
        "imho",
        "imo",
        "irc",
        "irl",
        "lmao",
        "lol",
        "memoserv",
        "nickserv",
        "nsfw",
        "omg",
        "op",
        "operserv",
        "pm",
        "pms",
        "rofl",
        "sasl",
        "scrollback",
        "tbh",
        "textchat",
        "tls",
        "whois",
        "whowas",
        "znc",
    }
)


def _normalize_apostrophes(word: str) -> str:
    return word.replace("’", "'")


def _strip_possessive(word: str) -> str:
    normalized = _normalize_apostrophes(word)
    if normalized.casefold().endswith("'s") and len(normalized) > 2:
        return normalized[:-2]
    return normalized


def _check_hyphenated_word(
    check_single: Callable[[str], bool | None], word: str
) -> bool | None:
    normalized = _normalize_apostrophes(word)
    if "-" not in normalized:
        return check_single(normalized)
    parts = [part for part in normalized.split("-") if len(part) >= 2]
    if not parts:
        return False
    results = [check_single(part) for part in parts]
    if any(res is None for res in results):
        return None
    return any(bool(res) for res in results)


def should_skip_spellcheck(
    value: str,
    start: int,
    end: int,
    word: str,
    ignored_words: set[str],
) -> bool:
    """Return whether an IRC or code/technical token should bypass spell checking."""
    previous = value[start - 1] if start else ""
    if len(word) < 2:
        return True
    if previous and previous in IRC_PREFIXES + "/":
        return True
    if any(ch.isdigit() or ch == "_" for ch in word):
        return True
    if word.isupper() or _CAMEL_CASE_PATTERN.search(word):
        return True

    normalized = _normalize_apostrophes(word)
    base = _strip_possessive(normalized)
    if normalized.casefold() in ignored_words or base.casefold() in ignored_words:
        return True

    return any(
        start >= span.start() and end <= span.end()
        for span in NON_PROSE_SPAN_PATTERN.finditer(value)
    )


class MacOSSpellChecker:
    """Thin, failure-safe wrapper around macOS's spelling service."""

    def __init__(self) -> None:
        self._checker = None
        self._not_found = None
        self._ns_range = None
        self._unavailable = False

    def _get_checker(self):
        if sys.platform != "darwin" or self._unavailable:
            return None
        if self._checker is not None:
            return self._checker

        appkit = util.find_library("AppKit")
        if appkit is None:
            return None

        try:
            cdll.LoadLibrary(appkit)
            from rubicon.objc import NSNotFound
            from rubicon.objc import NSRange
            from rubicon.objc import ObjCClass

            self._checker = ObjCClass("NSSpellChecker").sharedSpellChecker
            self._not_found = NSNotFound
            self._ns_range = NSRange
        except Exception:
            return None

        try:
            result = self._checker.checkSpellingOfString_startingAt_language_wrap_inSpellDocumentWithTag_wordCount_(
                "textchatspellcheckprobezz",
                0,
                "en",
                False,
                0,
                None,
            )
        except Exception:
            self._unavailable = True
            self._checker = None
            return None
        if result.location == self._not_found:
            self._unavailable = True
            self._checker = None
            return None
        return self._checker

    @lru_cache(maxsize=2048)
    def _check_single_cached(self, word: str) -> bool | None:
        checker = self._get_checker()
        if checker is None:
            return None

        try:
            result = checker.checkSpellingOfString_startingAt_language_wrap_inSpellDocumentWithTag_wordCount_(
                word,
                0,
                "en",
                False,
                0,
                None,
            )
        except Exception:
            self._unavailable = True
            self._checker = None
            return None
        return result.location != self._not_found

    def is_misspelled(self, word: str) -> bool | None:
        """Return whether macOS considers one word misspelled."""
        return _check_hyphenated_word(self._check_single_cached, word)

    def suggestions(self, word: str, limit: int) -> list[str]:
        """Return native macOS spelling guesses for *word*, up to *limit*."""
        checker = self._get_checker()
        if checker is None or self._ns_range is None or limit <= 0:
            return []
        normalized = _normalize_apostrophes(word)
        if not self.is_misspelled(normalized):
            return []
        try:
            guesses = (
                checker.guessesForWordRange_inString_language_inSpellDocumentWithTag_(
                    self._ns_range(0, len(normalized)),
                    normalized,
                    "en",
                    0,
                )
            )
        except Exception:
            return []
        if not guesses:
            return []
        return [str(item) for item in list(guesses)[:limit]]

    def correction(self, word: str) -> str | None:
        guesses = self.suggestions(word, 1)
        return guesses[0] if guesses else None


class PythonSpellChecker:
    """Cross-platform fallback spell checker backed by pyspellchecker."""

    def __init__(self) -> None:
        self._checker = None
        self._unavailable = False

    def _get_checker(self):
        if self._unavailable:
            return None
        if self._checker is not None:
            return self._checker

        try:
            from spellchecker import SpellChecker

            self._checker = SpellChecker(language="en")
        except (ImportError, OSError):
            self._unavailable = True
            return None
        return self._checker

    @lru_cache(maxsize=2048)
    def _check_single_cached(self, word: str) -> bool | None:
        checker = self._get_checker()
        if checker is None:
            return None
        key = word.casefold()
        if not checker.unknown([key]):
            return False
        base = _strip_possessive(key)
        if base != key and not checker.unknown([base]):
            return False
        return True

    def is_misspelled(self, word: str) -> bool | None:
        return _check_hyphenated_word(self._check_single_cached, word)

    def correction(self, word: str) -> str | None:
        suggestions = self.suggestions(word, 1)
        return suggestions[0] if suggestions else None

    def suggestions(self, word: str, limit: int) -> list[str]:
        checker = self._get_checker()
        if checker is None or limit <= 0:
            return []
        normalized = _normalize_apostrophes(word)
        if not self.is_misspelled(normalized):
            return []

        lookup = normalized.casefold()
        candidates = checker.candidates(lookup) or set()
        if not candidates:
            return []
        ordered = sorted(
            (candidate for candidate in candidates if candidate != lookup),
            key=lambda candidate: (-checker.word_usage_frequency(candidate), candidate),
        )
        return ordered[:limit]


class FallbackSpellChecker:
    def __init__(
        self, primary: MacOSSpellChecker, fallback: PythonSpellChecker
    ) -> None:
        self._primary = primary
        self._fallback = fallback

    def is_misspelled(self, word: str) -> bool:
        primary_result = self._primary.is_misspelled(word)
        if primary_result is not None:
            return primary_result
        return bool(self._fallback.is_misspelled(word))

    def correction(self, word: str) -> str | None:
        correction = self._primary.correction(word)
        return correction if correction is not None else self._fallback.correction(word)

    def suggestions(self, word: str, limit: int) -> list[str]:
        suggestions = self._primary.suggestions(word, limit)
        return suggestions or self._fallback.suggestions(word, limit)


class SpellcheckHighlighter(Highlighter):
    """Underline misspelled prose while leaving IRC-specific text alone."""

    def __init__(
        self,
        ignored_words: Callable[[], set[str]],
        is_ready: Callable[[], bool] = lambda: True,
    ) -> None:
        super().__init__()
        self._ignored_words = ignored_words
        self._is_ready = is_ready
        self._checker = (
            FallbackSpellChecker(MacOSSpellChecker(), PythonSpellChecker())
            if sys.platform == "darwin"
            else PythonSpellChecker()
        )

    def highlight(self, text: Text) -> None:
        if not self._is_ready():
            return
        value = text.plain
        ignored = {word.casefold() for word in self._ignored_words()}

        for match in WORD_PATTERN.finditer(value):
            word = match.group()
            start, end = match.span()

            if should_skip_spellcheck(value, start, end, word, ignored):
                continue

            if self._checker.is_misspelled(word):
                text.stylize("underline bold #ff5f5f", start, end)

    def correction(self, word: str) -> str | None:
        """Return the best correction offered by the active spell checker."""
        return self._checker.correction(word)

    def suggestions(self, word: str, limit: int) -> list[str]:
        return self._checker.suggestions(word, limit)

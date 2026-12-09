import asyncio
from types import SimpleNamespace

import textchat.db.base as db_base
import textchat.db.db as db_module
from rich.text import Text
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from textchat.db.db import ChannelOperations
from textchat.ircchat import TextChat
from textchat.screens.irc import IRCScreen
from textchat.screens.settings import SettingsScreen
from textchat.utils.spellcheck import FallbackSpellChecker
from textchat.utils.spellcheck import MacOSSpellChecker
from textchat.utils.spellcheck import PythonSpellChecker
from textchat.utils.spellcheck import should_skip_spellcheck
from textchat.utils.spellcheck import SpellcheckHighlighter
from textchat.utils.spellcheck import WORD_PATTERN
from textchat.widgets.input import ChatInput
from textual.widgets import Input


def _skipped_words(line: str, ignored: set[str] | None = None) -> set[str]:
    ignored_keys = {item.casefold() for item in (ignored or set())}
    checked: set[str] = set()
    for match in WORD_PATTERN.finditer(line):
        start, end = match.span()
        word = match.group()
        if not should_skip_spellcheck(line, start, end, word, ignored_keys):
            checked.add(word)
    return checked


def test_should_skip_spellcheck_filters_irc_domains_code_and_possessives():
    line = (
        "/whois @alice on #python-dev using ZNC and TLS, see "
        "https://docs.python.org/3/foo, docs.python.org, bob@libera.chat, "
        "/var/log/chat.log, get_server_info, ChatInput, utf8, and alice's teh helo"
    )
    checked = _skipped_words(line, ignored={"alice"})
    assert "alice" not in checked
    assert "alice's" not in checked
    assert "ZNC" not in checked
    assert "TLS" not in checked
    assert "get_server_info" not in checked
    assert "ChatInput" not in checked
    assert "utf8" not in checked
    assert "docs" not in checked
    assert "libera" not in checked
    assert "teh" in checked
    assert "helo" in checked


def test_python_spell_checker_handles_apostrophes_hyphens_and_suggestions():
    checker = PythonSpellChecker()
    assert checker.is_misspelled("don’t") is False
    assert checker.is_misspelled("self-hosted") is False
    assert checker.is_misspelled("well-known") is False
    assert checker.is_misspelled("cat's") is False
    assert checker.is_misspelled("teh") is True
    assert checker.is_misspelled("self-hostd") is True

    guesses = checker.suggestions("teh", 3)
    assert "the" in guesses
    assert checker.correction("teh") == guesses[0]


def test_macos_spell_checker_guesses_and_fallback_delegation():
    mac = MacOSSpellChecker()
    guesses_called = []

    class FakeChecker:
        def checkSpellingOfString_startingAt_language_wrap_inSpellDocumentWithTag_wordCount_(
            self, word, *_args
        ):
            return SimpleNamespace(location=0 if word == "teh" else 9223372036854775807)

        def guessesForWordRange_inString_language_inSpellDocumentWithTag_(
            self, ns_range, word, language, tag
        ):
            guesses_called.append((ns_range, word, language, tag))
            return ["the", "ten"] if word == "teh" else []

    mac._checker = FakeChecker()
    mac._not_found = 9223372036854775807
    mac._ns_range = lambda loc, length: (loc, length)

    assert mac.suggestions("teh", 2) == ["the", "ten"]
    assert mac.correction("teh") == "the"
    assert guesses_called == [
        ((0, 3), "teh", "en", 0),
        ((0, 3), "teh", "en", 0),
    ]

    py = PythonSpellChecker()
    fallback = FallbackSpellChecker(mac, py)
    # When macOS returns no guesses for another typo, fallback supplies pyspellchecker guesses.
    mac._checker.guessesForWordRange_inString_language_inSpellDocumentWithTag_ = (
        lambda *a: []
    )
    assert fallback.suggestions("speling", 3)


def test_chat_input_f2_corrects_preceding_word_and_f3_learns_word(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "spellcheck.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    monkeypatch.setattr(db_base, "engine", engine)
    monkeypatch.setattr(db_base, "Session", session_factory)
    monkeypatch.setattr(db_module, "Session", session_factory)
    monkeypatch.setattr(
        TextChat, "request_macos_notification_permission", lambda self: None
    )
    monkeypatch.setattr(
        TextChat, "send_macos_notification", lambda self, title, message: None
    )

    async def fake_picker(self):
        return None

    monkeypatch.setattr(TextChat, "show_network_picker", fake_picker)

    async def scenario():
        await db_base.create_table()
        ops = ChannelOperations()

        app = TextChat()
        async with app.run_test(size=(100, 40)) as pilot:
            await app.push_screen("irc")
            await pilot.pause()

            chat_input = app.get_screen("irc", IRCScreen).query_one(ChatInput)
            chat_input.highlighter = SpellcheckHighlighter(
                chat_input._ignored_words,
                chat_input._spellcheck_is_ready,
            )
            # Ensure deterministic PythonSpellChecker backend even if macOS XPC is unavailable.
            chat_input.highlighter._checker = PythonSpellChecker()

            # Cursor after trailing space still corrects preceding typo via F2.
            chat_input.value = "teh "
            chat_input.cursor_position = len(chat_input.value)
            chat_input.focus()
            await pilot.pause()

            await pilot.press("f2")
            await pilot.pause()
            first_fix = chat_input.value.strip()
            assert first_fix != "teh"
            assert chat_input._spellcheck_ready is True

            # Pressing F2 again cycles suggestions cleanly.
            await pilot.press("f2")
            await pilot.pause()
            assert chat_input.value.strip() != ""

            # Unknown jargon underlines, then F3 learns it into persistent dictionary.
            chat_input.value = "Using textchatium today"
            chat_input.cursor_position = len("Using textchat")
            await pilot.pause()
            chat_input._spellcheck_ready = True

            before_text = Text("Using textchatium today")
            chat_input.highlighter.highlight(before_text)
            assert any("bold" in str(span.style) for span in before_text.spans)

            await pilot.press("f3")
            await pilot.pause()

            assert "textchatium" in [
                w.casefold() for w in await ops.get_spellcheck_dictionary()
            ]
            after_text = Text("Using textchatium today")
            chat_input.highlighter.highlight(after_text)
            assert after_text.spans == []

            # Personal dictionary appears and saves cleanly in Settings.
            app.action_open_settings()
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)
            dict_input = app.screen.query_one("#spellcheck_dictionary", Input)
            assert "textchatium" in dict_input.value

            dict_input.value = "textchatium, myircword"
            save_btn = app.screen.query_one("#save-spellcheck")
            save_btn.scroll_visible(animate=False)
            await pilot.pause()
            await pilot.click("#save-spellcheck")
            await pilot.pause()

            saved_dict = await ops.get_spellcheck_dictionary()
            assert saved_dict == ["textchatium", "myircword"]

        await engine.dispose()

    asyncio.run(scenario())

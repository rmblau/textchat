from rich.console import Console
from textchat.ircchat import TextChat


def _style_at(text, offset):
    return text.get_style_at_offset(Console(), offset)


def test_message_text_applies_irc_foreground_and_background_colors():
    text = TextChat._message_text("12:34 <alice> \x0304,12red\x03 plain")
    color_start = text.plain.index("red")
    style = _style_at(text, color_start)

    assert text.plain == "12:34 <alice> red plain"
    assert style.color.get_truecolor().hex == "#ff0000"
    assert style.bgcolor.get_truecolor().hex == "#0000fc"


def test_irc_color_reset_removes_the_active_chat_color():
    text = TextChat._parse_irc_formatting("\x0303green\x03plain")

    assert text.plain == "greenplain"
    assert _style_at(text, 0).color.get_truecolor().hex == "#009300"
    assert _style_at(text, len("green")).color is None


def test_message_text_applies_an_extended_mirc_color():
    text = TextChat._parse_irc_formatting("\x0352extended")

    assert text.plain == "extended"
    assert _style_at(text, 0).color.get_truecolor().hex == "#ff0000"


def test_mirc_color_99_restores_the_default_foreground_only():
    text = TextChat._parse_irc_formatting("\x0316,52colored\x0399default")
    default_start = text.plain.index("default")

    assert _style_at(text, 0).color.get_truecolor().hex == "#470000"
    assert _style_at(text, 0).bgcolor.get_truecolor().hex == "#ff0000"
    assert _style_at(text, default_start).color is None
    assert _style_at(text, default_start).bgcolor.get_truecolor().hex == "#ff0000"


def test_urls_remain_linked_after_irc_colors_are_removed():
    text = TextChat._message_text("12:34 <alice> \x0312https://example.test\x03")
    url_start = text.plain.index("https://")

    assert text.plain == "12:34 <alice> https://example.test"
    assert _style_at(text, url_start).link == "https://example.test"

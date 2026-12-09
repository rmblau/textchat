import hashlib
import re

from rich.style import Style
from rich.text import Text
from textchat.widgets.chatmessage import ChatMessage

URL_PATTERN = re.compile(r"https?://[^\s<>\"']+")
CHANNEL_PATTERN = re.compile(r"(?<![A-Za-z0-9_:/.-])(?P<channel>#[A-Za-z0-9_.-]+)")
MESSAGE_PREFIX_PATTERN = re.compile(
    r"^(?P<time>\d{1,2}:\d{2}(?::\d{2})?(?:\s[AP]M)?) <(?P<nickname>[^>]+)> "
)
IRC_COLOR_PATTERN = re.compile(r"(?P<foreground>\d{1,2})(?:,(?P<background>\d{1,2}))?")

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

IRC_TOGGLE_ATTRIBUTES = {
    "\x02": "bold",
    "\x16": "reverse",
    "\x1d": "italic",
    "\x1e": "strike",
    "\x1f": "underline",
}


class MessageFormattingMixin:
    """mIRC/IRC formatting, nick coloring, and URL link styling helpers."""

    URL_PATTERN = URL_PATTERN
    CHANNEL_PATTERN = CHANNEL_PATTERN
    MESSAGE_PREFIX_PATTERN = MESSAGE_PREFIX_PATTERN
    IRC_COLOR_PATTERN = IRC_COLOR_PATTERN
    IRC_COLORS = IRC_COLORS
    IRC_EXTENDED_COLORS = IRC_EXTENDED_COLORS
    NICK_COLORS = NICK_COLORS
    _IRC_TOGGLE_ATTRIBUTES = IRC_TOGGLE_ATTRIBUTES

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

        url_spans: list[tuple[int, int]] = []
        for match in cls.URL_PATTERN.finditer(rendered_message):
            url = match.group().rstrip(".,!?;:)]}")
            if not url:
                continue

            start = match.start()
            end = start + len(url)
            url_spans.append((start, end))
            text.stylize("underline cyan", start, end)
            text.stylize(f"link {url}", start, end)

        for match in cls.CHANNEL_PATTERN.finditer(rendered_message):
            channel_name = match.group("channel").rstrip(".,!?;:)]}")
            if len(channel_name) < 2:
                continue
            start = match.start("channel")
            end = start + len(channel_name)
            if any(u_start <= start < u_end for u_start, u_end in url_spans):
                continue
            text.stylize("underline", start, end)
            text.stylize(Style.from_meta({"channel": channel_name}), start, end)

        return text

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
        """Convert IRC control codes in *message* into Rich styles."""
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
        """Return the fixed RGB color for an IRC color code."""
        if code < len(cls.IRC_COLORS):
            return cls.IRC_COLORS[code]
        if code < len(cls.IRC_COLORS) + len(cls.IRC_EXTENDED_COLORS):
            return cls.IRC_EXTENDED_COLORS[code - len(cls.IRC_COLORS)]
        return None

    @classmethod
    def _message_label(cls, message, classes=None):
        return ChatMessage(cls._message_text(message), markup=False, classes=classes)

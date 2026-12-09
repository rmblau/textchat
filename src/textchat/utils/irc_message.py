import fnmatch
import re

from irc.client import MessageTooLong

STATUS_PREFIXES = "@+%&~!"
STATUS_RANK_ORDER = "~&@!%+"
TOPIC_OP_PREFIXES = frozenset("~&@!")
CHANNEL_PREFIXES = "#&!+"


def is_channel_name(target: str | None) -> bool:
    """Return True if *target* starts with an IRC channel prefix."""
    return bool(target) and target[0] in CHANNEL_PREFIXES


def strip_status_prefixes(nickname: str) -> str:
    """Strip leading IRC channel status symbols from *nickname*."""
    return nickname.lstrip(STATUS_PREFIXES)


def normalize_ignore_mask(raw: str) -> str:
    """Normalize a nickname or hostmask pattern for ignore matching."""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    after_prefix = cleaned.lstrip(STATUS_PREFIXES)
    if "!" in cleaned or "@" in after_prefix or any(ch in cleaned for ch in "*?"):
        return cleaned
    return after_prefix


def format_ban_mask(target_or_mask: str) -> str:
    """Return a ban hostmask from a nickname or explicit ``nick!user@host`` mask."""
    cleaned = target_or_mask.strip()
    if not cleaned:
        return ""
    after_prefix = cleaned.lstrip(STATUS_PREFIXES)
    if "!" in cleaned or "@" in after_prefix:
        return cleaned
    return f"{after_prefix}!*@*" if after_prefix else ""


def match_ignore_mask(
    pattern: str,
    nickname: str,
    user: str | None = None,
    host: str | None = None,
) -> bool:
    """Return True if *nickname* (and optional *user*/*host*) matches *pattern*."""
    cleaned_pattern = pattern.strip().casefold()
    if not cleaned_pattern or not nickname:
        return False

    bare_nick = extract_irc_nickname(nickname).casefold()
    user_part = (user or "").casefold()
    host_part = (host or "").casefold()

    if "!" in cleaned_pattern:
        subject = f"{bare_nick}!{user_part}@{host_part}"
        return fnmatch.fnmatchcase(subject, cleaned_pattern)
    if "@" in cleaned_pattern:
        subject = f"{user_part}@{host_part}" if user_part else host_part
        return fnmatch.fnmatchcase(subject, cleaned_pattern) or fnmatch.fnmatchcase(
            f"{bare_nick}!{user_part}@{host_part}", cleaned_pattern
        )
    return fnmatch.fnmatchcase(bare_nick, cleaned_pattern)


def extract_irc_nickname(nickname: str) -> str:
    """Return the bare nickname, stripping prefixes and optional ``!user@host``."""
    return strip_status_prefixes(nickname).partition("!")[0]


def split_status_prefixes(nickname: str) -> tuple[str, str]:
    """Return ``(prefixes, bare_nickname)`` for a channel roster entry."""
    bare = strip_status_prefixes(nickname)
    return nickname[: len(nickname) - len(bare)], bare


def client_nickname_keys(client) -> set[str]:
    """Return normalized keys for the client's current and connection nicknames."""
    keys: set[str] = set()
    nickname = getattr(client, "nickname", None)
    if nickname:
        keys.add(extract_irc_nickname(nickname).casefold())
    conn = getattr(client, "connection", None)
    conn_nick = getattr(conn, "real_nickname", None)
    if not conn_nick:
        get_nick = getattr(conn, "get_nickname", None)
        if callable(get_nick):
            try:
                conn_nick = get_nick()
            except AttributeError:
                conn_nick = None
    if conn_nick and not any(ch.isspace() for ch in conn_nick):
        keys.add(extract_irc_nickname(conn_nick).casefold())
    return keys


def roster_has_topic_privilege(members, nick_keys: set[str]) -> bool:
    """Return True if any roster entry for *nick_keys* carries an op prefix."""
    for member in members:
        if extract_irc_nickname(member).casefold() not in nick_keys:
            continue
        prefixes, _ = split_status_prefixes(member)
        if set(prefixes) & TOPIC_OP_PREFIXES:
            return True
    return False


_STATUS_RANK = {symbol: index for index, symbol in enumerate(STATUS_RANK_ORDER)}
_UNPRIVILEGED_RANK = len(STATUS_RANK_ORDER)


def sort_channel_users(users, *, group_by_role: bool = False) -> list[str]:
    """Return *users* sorted alphabetically or grouped by role rank first."""
    if not group_by_role:
        return sorted(
            users, key=lambda nickname: strip_status_prefixes(nickname).casefold()
        )

    def role_sort_key(member: str) -> tuple[int, str]:
        prefixes, bare = split_status_prefixes(member)
        rank = min(
            (_STATUS_RANK.get(symbol, _UNPRIVILEGED_RANK) for symbol in prefixes),
            default=_UNPRIVILEGED_RANK,
        )
        return rank, bare.casefold()

    return sorted(users, key=role_sort_key)


def _next_chunk_slice(text: str, max_bytes: int, encoding: str) -> tuple[str, str]:
    """Split off the next UTF-8-safe chunk fitting within *max_bytes*."""
    if len(text.encode(encoding)) <= max_bytes:
        return text, ""

    byte_count = 0
    split_index = 0
    last_space_index: int | None = None

    for index, char in enumerate(text):
        char_len = len(char.encode(encoding))
        if byte_count + char_len > max_bytes:
            break
        byte_count += char_len
        split_index = index + 1
        if char.isspace():
            last_space_index = index

    if split_index == 0:
        raise MessageTooLong("Message character exceeds IRC 512-byte limit.")

    if last_space_index is not None and last_space_index > 0:
        chunk = text[:last_space_index].rstrip()
        remainder = text[last_space_index:].lstrip()
        if chunk:
            return chunk, remainder

    return text[:split_index], text[split_index:]


def split_irc_message(
    target: str,
    text: str,
    *,
    is_action: bool = False,
    command_name: str = "PRIVMSG",
    encoding: str = "utf-8",
    max_line_bytes: int = 512,
    hostmask_reserve: int = 64,
) -> list[str]:
    """Split outgoing text into chunks that stay within IRC's 512-byte limit."""
    if not text:
        return []

    wire_prefix = f"{command_name} {target} :"
    protocol_overhead = len(wire_prefix.encode(encoding)) + 2
    if is_action:
        protocol_overhead += len("\x01ACTION \x01".encode(encoding))

    hard_max_payload = max_line_bytes - protocol_overhead
    if hard_max_payload <= 0:
        raise MessageTooLong("Messages limited to 512 bytes including CR/LF")

    safe_budget = hard_max_payload - max(0, hostmask_reserve)
    max_payload = (
        safe_budget if safe_budget >= min(hard_max_payload, 64) else hard_max_payload
    )

    chunks: list[str] = []
    for paragraph in text.splitlines():
        remaining = paragraph
        while remaining:
            chunk, remaining = _next_chunk_slice(remaining, max_payload, encoding)
            if chunk:
                chunks.append(chunk)
    return chunks


def mentions_nickname(nickname: str | None, text: str | None) -> bool:
    """Return True if *text* mentions *nickname* as a case-insensitive whole word."""
    if not nickname or not text:
        return False

    pattern = re.compile(
        rf"(?<!\w){re.escape(nickname)}(?!\w)",
        re.IGNORECASE,
    )
    return bool(pattern.search(text))


def mentions_highlight(
    nickname: str | None,
    text: str | None,
    keywords=(),
) -> bool:
    """Return True if *text* matches *nickname* or any configured highlight keyword."""
    if not text:
        return False
    if mentions_nickname(nickname, text):
        return True
    return any(
        mentions_nickname(keyword.strip(), text)
        for keyword in keywords
        if keyword.strip()
    )

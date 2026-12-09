from dataclasses import dataclass
from dataclasses import field


@dataclass
class WhoisInfo:
    """Information returned by one IRC WHOIS response."""

    nickname: str
    username: str | None = None
    hostname: str | None = None
    realname: str | None = None
    server: str | None = None
    server_info: str | None = None
    account: str | None = None
    channels: list[str] = field(default_factory=list)
    idle_seconds: int | None = None
    error: str | None = None

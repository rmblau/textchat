"""Persistent per-network, per-target IRC chat logging."""
import os
import re
import threading
from datetime import datetime
from pathlib import Path

_UNSAFE_PATH_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def default_log_directory() -> Path:
    """Return the default directory used for IRC chat log files."""
    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    base_dir = (
        Path(xdg_data_home).expanduser()
        if xdg_data_home
        else Path.home() / ".local" / "share"
    )
    return base_dir / "textchat" / "logs"


def sanitize_log_segment(name: str, fallback: str = "_unknown") -> str:
    """Convert a network, channel, or nick into a safe single path segment."""
    cleaned = _UNSAFE_PATH_CHARS.sub("_", name.strip()).strip(".")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned


class ChatLogger:
    """Append-only plain-text logger organized by network, target, and date."""

    def __init__(
        self,
        enabled: bool = True,
        directory: str | Path | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.enabled = bool(enabled)
        self.directory = (
            Path(directory).expanduser() if directory else default_log_directory()
        )

    def configure(
        self,
        *,
        enabled: bool,
        directory: str | Path | None = None,
    ) -> None:
        """Update logging state and destination directory."""
        resolved = (
            Path(directory).expanduser() if directory else default_log_directory()
        )
        with self._lock:
            self.enabled = bool(enabled)
            self.directory = resolved

    def log_path(
        self,
        network: str,
        target: str,
        when: datetime | None = None,
    ) -> Path:
        """Return the dated log file path for *network* and *target*."""
        timestamp = when or datetime.now()
        network_segment = sanitize_log_segment(network.casefold(), fallback="default")
        target_segment = sanitize_log_segment(target.casefold(), fallback="server")
        return (
            self.directory
            / network_segment
            / target_segment
            / f"{timestamp:%Y-%m-%d}.log"
        )

    def log_message(
        self,
        network: str,
        target: str,
        line: str,
        *,
        when: datetime | None = None,
    ) -> Path | None:
        """Append one rendered chat line to the target's daily log file."""
        if not self.enabled or not target or not line:
            return None

        clean_line = line.replace("\r", " ").replace("\n", " ")
        with self._lock:
            if not self.enabled:
                return None
            path = self.log_path(network, target, when=when)
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(f"{clean_line}\n")
                return path
            except OSError:
                return None

    def read_recent_lines(
        self,
        network: str,
        target: str,
        limit: int = 100,
    ) -> list[str]:
        """Return up to the last *limit* logged lines for *network* and *target*."""
        if limit <= 0 or not target:
            return []

        with self._lock:
            network_segment = sanitize_log_segment(
                network.casefold(), fallback="default"
            )
            target_segment = sanitize_log_segment(target.casefold(), fallback="server")
            target_dir = self.directory / network_segment / target_segment
            if not target_dir.is_dir():
                return []

            log_files = sorted(target_dir.glob("*.log"))
            lines: list[str] = []
            for log_file in reversed(log_files):
                try:
                    file_lines = log_file.read_text(encoding="utf-8").splitlines()
                except OSError:
                    continue
                if len(file_lines) >= limit - len(lines):
                    needed = limit - len(lines)
                    lines = file_lines[-needed:] + lines
                    break
                lines = file_lines + lines
            return lines

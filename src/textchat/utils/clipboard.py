"""System clipboard integration for platforms and terminals beyond OSC 52."""
import os
import shutil
import subprocess
import sys

_CLIPBOARD_TIMEOUT_SECONDS = 2


def _copy_commands() -> tuple[list[str], ...]:
    """Return candidate commands for writing text to the OS clipboard."""
    if sys.platform == "darwin":
        return (["pbcopy"],)
    if sys.platform == "win32":
        return (["clip"],)

    x11_commands = (
        ["xclip", "-selection", "clipboard"],
        ["xsel", "--clipboard", "--input"],
    )
    wayland_commands = (["wl-copy"],)
    if os.environ.get("WAYLAND_DISPLAY"):
        return wayland_commands + x11_commands
    return x11_commands + wayland_commands


def _paste_commands() -> tuple[list[str], ...]:
    """Return candidate commands for reading text from the OS clipboard."""
    if sys.platform == "darwin":
        return (["pbpaste"],)
    if sys.platform == "win32":
        return (["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],)

    x11_commands = (
        ["xclip", "-selection", "clipboard", "-o"],
        ["xsel", "--clipboard", "--output"],
    )
    wayland_commands = (["wl-paste", "--no-newline"],)
    if os.environ.get("WAYLAND_DISPLAY"):
        return wayland_commands + x11_commands
    return x11_commands + wayland_commands


def copy_to_system_clipboard(text: str) -> bool:
    """Copy *text* to the OS clipboard if a clipboard utility is available."""
    for command in _copy_commands():
        if shutil.which(command[0]) is None:
            continue
        try:
            subprocess.run(
                command,
                input=text,
                text=True,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_CLIPBOARD_TIMEOUT_SECONDS,
            )
            return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def read_from_system_clipboard() -> str | None:
    """Read text from the OS clipboard, or return ``None`` if unavailable."""
    for command in _paste_commands():
        if shutil.which(command[0]) is None:
            continue
        try:
            result = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                check=True,
                timeout=_CLIPBOARD_TIMEOUT_SECONDS,
            )
            return result.stdout
        except (OSError, subprocess.SubprocessError):
            continue
    return None

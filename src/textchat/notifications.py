import asyncio
import shutil
import subprocess
import sys
from ctypes import cdll
from ctypes import util


if sys.platform == "darwin":
    from desktop_notifier import DesktopNotifier
    from rubicon.objc import ObjCClass

    _notifier = DesktopNotifier(app_name="TextChat")
else:
    ObjCClass = None
    _notifier = None


def iterm2_is_foreground() -> bool:
    """Return True while iTerm2 is the active macOS application."""
    if _notifier is None or ObjCClass is None:
        return False

    appkit = util.find_library("AppKit")
    if appkit is None:
        return False
    cdll.LoadLibrary(appkit)

    workspace_class = ObjCClass("NSWorkspace")
    workspace_class.declare_class_property("sharedWorkspace")
    workspace = workspace_class.sharedWorkspace
    frontmost_app = workspace.frontmostApplication

    return (
        frontmost_app is not None
        and str(frontmost_app.bundleIdentifier) == "com.googlecode.iterm2"
    )


def activate_iterm2() -> None:
    """Launch iTerm2 if needed, or bring it to the foreground."""
    subprocess.run(
        ["open", "-b", "com.googlecode.iterm2"],
        check=False,
    )


async def _send_linux_notification(title: str, message: str) -> None:
    """Send a desktop notification via ``notify-send`` on Linux when available."""
    notify_send = shutil.which("notify-send")
    if not notify_send:
        return
    try:
        proc = await asyncio.create_subprocess_exec(
            notify_send,
            "--app-name=TextChat",
            title,
            message,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()
    except OSError:
        pass


async def send_desktop_notification(
    title: str,
    message: str,
    *,
    on_clicked=None,
) -> None:
    """Send a native desktop notification on macOS or Linux."""
    if sys.platform == "darwin":
        if _notifier is None or iterm2_is_foreground():
            return

        def handle_click() -> None:
            activate_iterm2()
            if callable(on_clicked):
                on_clicked()

        await _notifier.send(
            title=title,
            message=message,
            on_clicked=handle_click,
        )
        return

    if sys.platform.startswith("linux"):
        await _send_linux_notification(title, message)


async def request_desktop_notification_permission() -> bool:
    """Ask macOS for notification permission; always succeeds elsewhere."""
    if sys.platform != "darwin":
        return True
    if _notifier is None:
        return False
    return await _notifier.request_authorisation()

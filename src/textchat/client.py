import os
import socket
import ssl
import threading
import time
from datetime import datetime

import irc
from irc.client import SimpleIRCClient

from .db.db import ChannelOperations  # noqa: F401 - kept for test monkeypatching
from .irc.capabilities import CapNegotiationMixin
from .irc.channels import ChannelAndRosterMixin
from .irc.commands import ClientCommandsMixin
from .irc.models import WhoisInfo  # noqa: F401 - re-exported
from .irc.status_replies import ERROR_NUMERIC_DEFAULTS
from .irc.status_replies import INFO_NUMERIC_EVENTS
from .irc.status_replies import ServerRepliesMixin
from .irc.whois import WhoisMixin
from .utils.irc_message import extract_irc_nickname
from .utils.irc_message import match_ignore_mask

_FALLBACK_CA_FILES = (
    "/private/etc/ssl/cert.pem",
    "/etc/ssl/cert.pem",
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/opt/homebrew/etc/ca-certificates/cert.pem",
    "/usr/local/etc/ca-certificates/cert.pem",
    "/opt/homebrew/etc/openssl@3/cert.pem",
    "/usr/local/etc/openssl@3/cert.pem",
)


def _certifi_ca_path() -> str | None:
    try:
        import certifi
    except ImportError:
        return None
    path = certifi.where()
    return path if path and os.path.isfile(path) else None


def _create_tls_context(*, verify_tls: bool = True) -> ssl.SSLContext:
    """Create an SSLContext, falling back to certifi/system CAs if store is empty."""
    context = ssl.create_default_context()
    if not verify_tls:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context

    if context.cert_store_stats().get("x509_ca", 0) > 0:
        return context

    candidates: list[str] = []
    certifi_path = _certifi_ca_path()
    if certifi_path:
        candidates.append(certifi_path)
    candidates.extend(_FALLBACK_CA_FILES)

    for cafile in candidates:
        if not os.path.isfile(cafile):
            continue
        try:
            fallback = ssl.create_default_context(cafile=cafile)
        except (OSError, ssl.SSLError):
            continue
        if fallback.cert_store_stats().get("x509_ca", 0) > 0:
            return fallback

    return context


class IRCApp(
    CapNegotiationMixin,
    ServerRepliesMixin,
    ChannelAndRosterMixin,
    WhoisMixin,
    ClientCommandsMixin,
    SimpleIRCClient,
):
    """Stateful IRC/ZNC protocol client backed by focused IRC mixins."""

    PING_INTERVAL_SECONDS = 30.0
    PING_TIMEOUT_SECONDS = 15.0
    CONNECT_TIMEOUT_SECONDS = 15.0
    ECHO_WINDOW_SECONDS = 15.0

    def __init__(
        self,
        app,
        server_list,
        nickname,
        realname,
        ident_password=None,
        znc_username=None,
        znc_network=None,
        use_tls=False,
        verify_tls=True,
        channels=None,
        sasl_login=None,
        ping_interval=None,
        ping_timeout=None,
        connect_timeout=None,
    ):
        super().__init__()

        self.app = app
        self.server_list = server_list
        self.server_name = server_list[0][0]
        self.server_port = int(server_list[0][1])

        self.nickname = nickname
        self.realname = realname
        self.ident_password = ident_password

        # Optional ZNC connection settings.
        self.znc_username = znc_username
        self.znc_network = znc_network
        self.use_tls = use_tls
        self.verify_tls = bool(verify_tls)

        self.channels = channels if channels is not None else []
        self.sasl_login = sasl_login

        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._welcome_timer: threading.Timer | None = None
        self._running = False
        self._stopping = False
        self._intentional_stop = False
        self._connection_lost_notified = False
        self._last_activity = 0.0
        self._ping_sent_at: float | None = None
        self.ping_interval = (
            self.PING_INTERVAL_SECONDS if ping_interval is None else ping_interval
        )
        self.ping_timeout = (
            self.PING_TIMEOUT_SECONDS if ping_timeout is None else ping_timeout
        )
        self.connect_timeout = (
            self.CONNECT_TIMEOUT_SECONDS if connect_timeout is None else connect_timeout
        )
        self.channel_users = {}
        self.channel_user_modes = {}
        self.channel_names = {}
        self._names_in_progress = set()
        self._whois_requests = {}
        self._whowas_requests = {}
        self._channel_list_entries = []
        self._list_browser_active = False
        self._list_browser_last_update = 0.0
        self.isupport = {}
        self.enabled_caps = set()
        self._available_caps = set()
        self._cap_in_progress = False
        self._pending_sasl = False
        self.away_users = {}
        self.user_accounts = {}
        self.user_modes = set()
        self._welcomed = False
        self._nick_retry_count = 0

    @staticmethod
    def _channel_key(channel):
        return channel.casefold()

    @staticmethod
    def _nickname_key(nickname):
        return extract_irc_nickname(nickname).casefold()

    @property
    def supports_echo_message(self) -> bool:
        """Return whether the server negotiated IRCv3 ``echo-message``."""
        return "echo-message" in self.enabled_caps

    @staticmethod
    def _parse_server_time(event) -> tuple[datetime, bool]:
        """Return ``(local_datetime, from_server_tag)`` for an IRC event."""
        for tag in getattr(event, "tags", None) or ():
            if not isinstance(tag, dict) or tag.get("key") != "time":
                continue
            raw_value = tag.get("value")
            if not raw_value:
                continue
            normalized = (
                f"{raw_value[:-1]}+00:00" if raw_value.endswith("Z") else raw_value
            )
            try:
                parsed = datetime.fromisoformat(normalized)
            except ValueError:
                continue
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone()
            return parsed, True
        return datetime.now(), False

    def _format_datetime(self, dt: datetime | None = None) -> str:
        """Format a local datetime using the app's configured timestamp format."""
        target = dt or datetime.now()
        formatter = getattr(self.app, "format_timestamp", None)
        if callable(formatter):
            return formatter(target)
        return f"{target.hour}:{target.minute:02d}"

    def _format_event_time(self, event) -> tuple[str, datetime, bool]:
        """Format an event timestamp using IRCv3 ``server-time`` if present."""
        dt, from_server = self._parse_server_time(event)
        return self._format_datetime(dt), dt, from_server

    def _is_live_echo(self, event_dt: datetime, from_server: bool) -> bool:
        """Return True when a self-authored message is a live echo vs playback."""
        if not self.supports_echo_message:
            return False
        if not from_server:
            return True
        now = datetime.now().astimezone()
        target_dt = event_dt.astimezone() if event_dt.tzinfo else event_dt.astimezone()
        return abs((now - target_dt).total_seconds()) <= self.ECHO_WINDOW_SECONDS

    def _dispatcher(self, connection, event):
        if self._stopping:
            return
        self._last_activity = time.monotonic()
        self._ping_sent_at = None
        super()._dispatcher(connection, event)

    def start_event_loop(self):
        if self._running:
            return

        self._running = True
        self._stopping = False
        self._intentional_stop = False
        self._connection_lost_notified = False
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._irc_event_loop,
            name="irc-reactor",
            daemon=True,
        )
        self._thread.start()

    def _force_close_socket(self) -> None:
        """Close any underlying socket so dead or half-open connections die cleanly."""
        connection = getattr(self, "connection", None)
        if connection is None:
            return

        try:
            if hasattr(connection, "connected"):
                delattr(connection, "connected")
        except Exception:
            pass

        sock = getattr(connection, "socket", None)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
            try:
                delattr(connection, "socket")
            except Exception:
                pass

    def _disconnect_connection(self) -> None:
        """Send IRC QUIT when possible and ensure the socket is closed completely."""
        try:
            if self.connection.is_connected():
                self.connection.disconnect("Textchat exiting")
        except Exception:
            pass
        finally:
            self._force_close_socket()

    def _notify_connection_lost(self, reason: str) -> None:
        """Notify the UI once when an active connection drops unexpectedly."""
        if self._intentional_stop or self._connection_lost_notified:
            return
        self._connection_lost_notified = True
        handler = getattr(self.app, "handle_connection_lost", None)
        if callable(handler):
            handler(reason)

    def _irc_event_loop(self):
        lost_reason: str | None = None
        try:
            self.start()
        except ssl.SSLCertVerificationError as exc:
            detail = getattr(exc, "verify_message", None) or str(exc)
            lost_reason = (
                f"TLS certificate verification failed ({detail}). "
                "For self-signed certificates, uncheck 'Verify TLS certificate' "
                "in Settings."
            )
        except Exception as exc:
            lost_reason = str(exc) or "Connection lost"
        finally:
            self._running = False
            self._stopping = True
            if self._welcome_timer is not None:
                self._welcome_timer.cancel()
                self._welcome_timer = None
            if self._intentional_stop:
                self._disconnect_connection()
            else:
                self._force_close_socket()
                self._notify_connection_lost(lost_reason or "Connection lost")

    def stop(self):
        """Signal the IRC loop to quit, disconnect cleanly, and wait briefly."""
        self._intentional_stop = True
        if self._stopping:
            return

        self._stopping = True
        self._running = False
        self._stop_event.set()
        if self._welcome_timer is not None:
            self._welcome_timer.cancel()
            self._welcome_timer = None

        thread = self._thread
        if thread is not None and thread.is_alive():
            if threading.current_thread() is not thread:
                thread.join(timeout=1.5)
            return

        self._disconnect_connection()

    def _check_keepalive(self) -> None:
        """Detect silent/half-open connections with IRC PING/PONG timeouts."""
        if (
            not self._running
            or self._stop_event.is_set()
            or self.ping_interval <= 0
            or not self.connection.is_connected()
        ):
            return

        now = time.monotonic()
        if self._ping_sent_at is None:
            if now - self._last_activity >= self.ping_interval:
                self.connection.ping("textchat-keepalive")
                self._ping_sent_at = now
        elif now - self._ping_sent_at >= self.ping_timeout:
            raise ConnectionError("Connection timed out")

    def start(self):
        # Normal IRC: username is the nickname.
        # ZNC: username becomes "znc-user/network".
        username = self.znc_username or self.nickname
        if self.znc_username and self.znc_network:
            username = f"{self.znc_username}/{self.znc_network}"

        options = {
            "server": self.server_name,
            "port": self.server_port,
            "nickname": self.nickname,
            "username": username,
            "ircname": self.realname,
            "password": self.ident_password,
        }

        # TLS is independent of SASL and port number.
        def connect_wrapper(sock):
            if self.connect_timeout is not None:
                sock.settimeout(self.connect_timeout)
            if self.use_tls:
                context = _create_tls_context(verify_tls=self.verify_tls)
                return context.wrap_socket(
                    sock,
                    server_hostname=self.server_name,
                )
            return sock

        options["connect_factory"] = irc.connection.Factory(wrapper=connect_wrapper)

        # Leave this false for ordinary ZNC PASS authentication.
        # When enabled, python-irc uses the password for SASL instead of PASS.
        if self.sasl_login:
            options["sasl_login"] = username

        self.connect(**options)
        sock = getattr(self.connection, "socket", None)
        if sock is not None:
            sock.settimeout(None)

        self._last_activity = time.monotonic()
        self._ping_sent_at = None
        while self._running and not self._stop_event.is_set():
            self.reactor.process_once(timeout=0.1)
            self._check_keepalive()

    def _schedule_connected_notice(self) -> None:
        """Notify the UI shortly after welcome without blocking the reactor."""
        if self._welcome_timer is not None:
            self._welcome_timer.cancel()

        def notify_connected() -> None:
            if not self._stopping and self._running:
                self.app.notify("Connected!")

        timer = threading.Timer(7.0, notify_connected)
        timer.daemon = True
        self._welcome_timer = timer
        timer.start()

    def _is_event_ignored(self, event) -> bool:
        """Return True when *event*'s sender matches an active ignore mask."""
        source = getattr(event, "source", None)
        nick = getattr(source, "nick", None) if source else None
        if not nick or self._nickname_key(nick) == self._nickname_key(self.nickname):
            return False
        masks = tuple(getattr(self.app, "ignore_masks", ()) or ()) + tuple(
            getattr(self, "ignore_masks", ()) or ()
        )
        if not masks:
            return False
        user = getattr(source, "user", None)
        host = getattr(source, "host", None)
        return any(match_ignore_mask(mask, nick, user, host) for mask in masks)

    def on_pubmsg(self, connection, event):
        if self._is_event_ignored(event):
            return
        sender = event.source.nick
        message = event.arguments[0]
        channel = event.target
        timestamp, event_dt, from_server = self._format_event_time(event)
        is_self = self._nickname_key(sender) == self._nickname_key(self.nickname)

        if is_self:
            self.app.handle_irc_message(
                timestamp,
                channel,
                sender,
                message,
                classes=None,
                mark_unread=False,
                scroll_to_end=self._is_live_echo(event_dt, from_server),
                allow_highlight=False,
            )
            return

        self.app.handle_irc_message(
            timestamp,
            channel,
            sender,
            message,
            classes=None,
        )

    def _handle_private_message(self, event):
        """Route a direct message or NOTICE to its private-message tab."""
        if self._is_event_ignored(event):
            return
        message = event.arguments[0]
        user = event.source.nick
        timestamp, event_dt, from_server = self._format_event_time(event)
        is_self = self._nickname_key(user) == self._nickname_key(self.nickname)

        if is_self:
            peer = event.target or user
            self.app.handle_private_message(
                timestamp,
                user,
                message,
                classes=None,
                tab_target=peer,
                is_self=True,
                scroll_to_end=self._is_live_echo(event_dt, from_server),
            )
            return

        self.app.handle_private_message(
            timestamp,
            user,
            message,
            classes=None,
        )

    def on_privmsg(self, connection, event):
        self._handle_private_message(event)

    def on_action(self, connection, event):
        """Display CTCP ACTION messages (the IRC representation of /me)."""
        if self._is_event_ignored(event):
            return
        sender = event.source.nick
        action = event.arguments[0]
        target = event.target
        timestamp, event_dt, from_server = self._format_event_time(event)
        is_self = self._nickname_key(sender) == self._nickname_key(self.nickname)

        if target and target[0] in "#&!+":
            if is_self:
                self.app.handle_irc_action(
                    timestamp,
                    target,
                    sender,
                    action,
                    mark_unread=False,
                    scroll_to_end=self._is_live_echo(event_dt, from_server),
                    allow_highlight=False,
                )
            else:
                self.app.handle_irc_action(
                    timestamp,
                    target,
                    sender,
                    action,
                )
        elif is_self:
            peer = target or sender
            self.app.handle_private_action(
                timestamp,
                sender,
                action,
                tab_target=peer,
                is_self=True,
                scroll_to_end=self._is_live_echo(event_dt, from_server),
            )
        else:
            self.app.handle_private_action(
                timestamp,
                sender,
                action,
            )

    def on_ctcp(self, connection, event):
        """Respond to standard CTCP queries (VERSION/PING/TIME) and log them."""
        arguments = getattr(event, "arguments", None) or []
        if not arguments:
            return
        ctcp_cmd = arguments[0].upper()
        if ctcp_cmd == "ACTION":
            return
        if self._is_event_ignored(event):
            return

        sender = (
            event.source.nick if getattr(event, "source", None) else self.server_name
        )
        param = arguments[1] if len(arguments) > 1 else ""
        if ctcp_cmd == "VERSION":
            self.connection.ctcp_reply(sender, "VERSION TextChat IRC client")
        elif ctcp_cmd == "PING":
            self.connection.ctcp_reply(sender, f"PING {param}".strip())
        elif ctcp_cmd == "TIME":
            now_str = datetime.now().astimezone().strftime("%a %b %d %H:%M:%S %Y %Z")
            self.connection.ctcp_reply(sender, f"TIME {now_str}")

        detail = f"CTCP {ctcp_cmd}" + (f" {param}" if param else "")
        self._emit_server_status(
            sender, detail, event, classes="italics", mark_unread=False
        )

    def on_ctcpreply(self, connection, event):
        """Log incoming CTCP replies (e.g. VERSION or PING responses)."""
        if self._is_event_ignored(event):
            return
        arguments = getattr(event, "arguments", None) or []
        if not arguments:
            return
        sender = (
            event.source.nick if getattr(event, "source", None) else self.server_name
        )
        ctcp_cmd = arguments[0].upper()
        param = " ".join(arguments[1:]).strip()
        detail = (
            f"CTCP {ctcp_cmd} reply: {param}" if param else f"CTCP {ctcp_cmd} reply"
        )
        self._emit_server_status(
            sender, detail, event, classes="italics", mark_unread=True
        )

    def on_disconnect(self, connection, event):
        """Kill any remaining socket state and notify the UI on unexpected drops."""
        self._stopping = True
        self._running = False
        self._list_browser_active = False
        self._stop_event.set()
        if self._welcome_timer is not None:
            self._welcome_timer.cancel()
            self._welcome_timer = None
        self._force_close_socket()
        reason = (
            event.arguments[0]
            if getattr(event, "arguments", None) and event.arguments[0]
            else "Connection lost"
        )
        self._notify_connection_lost(reason)


def _bind_irc_handlers() -> None:
    """Attach MOTD/server-info and numeric error handlers onto IRCApp."""
    for event_name in INFO_NUMERIC_EVENTS:
        handler_name = f"on_{event_name}"
        if hasattr(IRCApp, handler_name):
            continue

        def info_handler(self, connection, event):
            self._handle_server_info(event)

        setattr(IRCApp, handler_name, info_handler)

    for event_name, default_message in ERROR_NUMERIC_DEFAULTS.items():
        handler_name = f"on_{event_name}"
        if hasattr(IRCApp, handler_name):
            continue

        def error_handler(self, connection, event, _default=default_message):
            self._handle_numeric_error(event, _default)

        setattr(IRCApp, handler_name, error_handler)


_bind_irc_handlers()

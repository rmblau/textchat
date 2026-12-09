import base64

import irc.connection
from irc.client import Event
from irc.client import ServerConnectionError


class CapNegotiationMixin:
    """IRCv3 CAP LS 302 negotiation and SASL PLAIN authentication."""

    DESIRED_CAPABILITIES = (
        "multi-prefix",
        "server-time",
        "znc.in/server-time-iso",
        "echo-message",
        "away-notify",
        "account-notify",
    )

    def connect(
        self,
        server,
        port,
        nickname,
        password=None,
        username=None,
        ircname=None,
        connect_factory=irc.connection.Factory(),
        sasl_login=None,
    ):
        """Open the IRC socket and pipeline IRCv3 ``CAP LS 302`` before login."""
        conn = self.connection
        if conn.connected:
            conn.disconnect("Changing servers")

        conn.buffer = conn.buffer_class()
        conn.handlers = {}
        conn.real_server_name = ""
        conn.real_nickname = nickname
        conn.server = server
        conn.port = port
        conn.server_address = (server, port)
        conn.nickname = nickname
        conn.username = username or nickname
        conn.ircname = ircname or nickname
        conn.password = password
        conn.connect_factory = connect_factory
        conn.sasl_login = sasl_login

        try:
            conn.socket = conn.connect_factory(conn.server_address)
        except OSError as ex:
            raise ServerConnectionError(f"Couldn't connect to socket: {ex}") from ex

        conn.connected = True
        self.reactor._on_connect(conn.socket)

        self._cap_in_progress = True
        self._available_caps = set()
        self.enabled_caps = set()
        self._pending_sasl = False

        conn.cap("LS", "302")
        if password and not sasl_login:
            conn.pass_(password)
        conn.nick(conn.nickname)
        conn.user(conn.username, conn.ircname)
        return conn

    def _finish_cap_negotiation(self, connection) -> None:
        if not self._cap_in_progress:
            return
        self._cap_in_progress = False
        self._pending_sasl = False
        connection.cap("END")

    def _select_capabilities(self, available: set[str]) -> list[str]:
        requested: list[str] = []
        if self.sasl_login and self.ident_password:
            if "sasl" in available:
                requested.append("sasl")
            else:
                self.app.notify("Server does not support SASL.", severity="error")

        if "server-time" in available:
            requested.append("server-time")
        elif "znc.in/server-time-iso" in available:
            requested.append("znc.in/server-time-iso")

        for cap in ("multi-prefix", "echo-message", "away-notify", "account-notify"):
            if cap in available:
                requested.append(cap)
        return requested

    def _handle_cap_ls(self, connection, arguments: list[str]) -> None:
        is_multiline = len(arguments) >= 3 and arguments[1] == "*"
        cap_payload = (
            arguments[2]
            if is_multiline
            else (arguments[1] if len(arguments) > 1 else "")
        )
        for token in cap_payload.split():
            cap_name = token.partition("=")[0]
            if cap_name:
                self._available_caps.add(cap_name)

        if is_multiline:
            return

        requested = self._select_capabilities(self._available_caps)
        if requested:
            connection.cap("REQ", *requested)
        else:
            self._finish_cap_negotiation(connection)

    def _handle_cap_ack(self, connection, arguments: list[str]) -> None:
        acked = " ".join(arguments[1:]).split()
        self.enabled_caps.update(cap.lstrip("-~=") for cap in acked)
        if "sasl" in self.enabled_caps and self.sasl_login and self.ident_password:
            self._pending_sasl = True
            connection.send_items("AUTHENTICATE", "PLAIN")
            return
        self._finish_cap_negotiation(connection)

    def on_cap(self, connection, event):
        """Negotiate IRCv3 capabilities (multi-prefix, server-time, echo, away, SASL)."""
        if not event.arguments:
            return

        subcommand = event.arguments[0].upper()
        if subcommand == "LS":
            self._handle_cap_ls(connection, event.arguments)
        elif subcommand == "ACK":
            self._handle_cap_ack(connection, event.arguments)
        elif subcommand == "NAK":
            if (
                self.sasl_login
                and self.ident_password
                and "sasl" in event.arguments[1:]
            ):
                self.app.notify("Server refused SASL authentication.", severity="error")
            self._finish_cap_negotiation(connection)

    def on_authenticate(self, connection, event):
        """Send SASL PLAIN credentials when prompted during CAP negotiation."""
        if not self._pending_sasl or event.target != "+":
            return
        auth_string = base64.b64encode(
            connection.encode(f"\x00{connection.sasl_login}\x00{connection.password}")
        ).decode()
        connection.send_items("AUTHENTICATE", auth_string)

    def on_saslsuccess(self, connection, event):
        """Finish capability negotiation once SASL succeeds."""
        self._finish_cap_negotiation(connection)

    def on_saslfail(self, connection, event):
        """Surface SASL failure and finish capability negotiation."""
        detail = (
            event.arguments[-1] if event.arguments else "SASL authentication failed"
        )
        self.app.notify(detail, severity="error")
        connection._handle_event(Event("login_failed", event.target, event.arguments))
        self._finish_cap_negotiation(connection)

    def on_invalidcapcmd(self, connection, event):
        """End capability negotiation cleanly if a server rejects CAP."""
        self._finish_cap_negotiation(connection)

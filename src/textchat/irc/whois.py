from textchat.irc.models import WhoisInfo
from textchat.utils.irc_message import strip_status_prefixes


class WhoisMixin:
    """WHOIS and WHOWAS request tracking and numeric response handlers."""

    def request_whois(self, nickname):
        """Request WHOIS data and retain the response until it is complete."""
        nickname = strip_status_prefixes(nickname)
        if not nickname:
            return

        self._whois_requests[nickname.casefold()] = WhoisInfo(nickname=nickname)
        self.connection.whois(nickname)

    def request_whowas(self, nickname: str) -> None:
        """Request WHOWAS history and display it in the WHOIS modal when complete."""
        nickname = strip_status_prefixes(nickname)
        if not nickname:
            return

        self._whowas_requests[nickname.casefold()] = WhoisInfo(nickname=nickname)
        self.connection.whowas(nickname)

    def _whois_info(self, event):
        if not event.arguments:
            return None

        return self._whois_requests.get(event.arguments[0].casefold())

    def _whowas_info(self, event):
        if not event.arguments:
            return None

        return self._whowas_requests.get(event.arguments[0].casefold())

    def on_whoisuser(self, connection, event):
        # RPL_WHOISUSER: <nick> <username> <host> * :<real name>
        info = self._whois_info(event)
        if info is not None and len(event.arguments) >= 5:
            info.username = event.arguments[1]
            info.hostname = event.arguments[2]
            info.realname = event.arguments[4]

    def on_whowasuser(self, connection, event):
        # RPL_WHOWASUSER: <nick> <username> <host> * :<real name>
        info = self._whowas_info(event)
        if info is not None and len(event.arguments) >= 5:
            info.username = event.arguments[1]
            info.hostname = event.arguments[2]
            info.realname = event.arguments[4]

    def on_whoisserver(self, connection, event):
        # RPL_WHOISSERVER: <nick> <server> :<server description>
        info = self._whois_info(event) or self._whowas_info(event)
        if info is not None and len(event.arguments) >= 3:
            info.server = event.arguments[1]
            info.server_info = event.arguments[2]

    def on_whoischannels(self, connection, event):
        info = self._whois_info(event)
        if info is not None and len(event.arguments) >= 2:
            info.channels = event.arguments[1].split()

    def on_whoisidle(self, connection, event):
        info = self._whois_info(event)
        if info is not None and len(event.arguments) >= 2:
            try:
                info.idle_seconds = int(event.arguments[1])
            except ValueError:
                pass

    def on_whoisaccount(self, connection, event):
        info = self._whois_info(event)
        if info is not None and len(event.arguments) >= 2:
            info.account = event.arguments[1]

    def on_nosuchnick(self, connection, event):
        info = self._whois_info(event)
        if info is None:
            if event.arguments:
                self._handle_numeric_error(event, "No such nick/channel")
            return

        info.error = event.arguments[-1] if len(event.arguments) > 1 else "No such nick"
        self._whois_requests.pop(info.nickname.casefold(), None)
        self.app.handle_whois_result(info)

    def on_endofwhois(self, connection, event):
        info = self._whois_info(event)
        if info is None:
            return

        self._whois_requests.pop(info.nickname.casefold(), None)
        self.app.handle_whois_result(info)

    def on_wasnosuchnick(self, connection, event):
        """Resolve a pending WHOWAS error or fall back to Status logging."""
        info = self._whowas_info(event)
        if info is None:
            if event.arguments:
                self._handle_numeric_error(event, "There was no such nickname")
            return

        info.error = (
            event.arguments[-1]
            if len(event.arguments) > 1
            else "There was no such nickname"
        )
        self._whowas_requests.pop(info.nickname.casefold(), None)
        self.app.handle_whois_result(info)

    def on_endofwhowas(self, connection, event):
        info = self._whowas_info(event)
        if info is None:
            return

        self._whowas_requests.pop(info.nickname.casefold(), None)
        self.app.handle_whois_result(info)

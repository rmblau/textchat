import asyncio
import ssl
from types import SimpleNamespace

import textchat.client as client_module
import textchat.db.base as db_base
import textchat.db.db as db_module
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from textchat.client import _create_tls_context
from textchat.client import IRCApp
from textchat.db.db import ChannelOperations
from textchat.ircchat import TextChat
from textchat.screens.settings import SettingsScreen
from textchat.widgets.address import ServerAddress
from textchat.widgets.address import ServerPort
from textchat.widgets.nickname import Nickname
from textual.widgets import Checkbox
from textual.widgets import Input


def test_create_tls_context_falls_back_when_default_store_empty(monkeypatch, tmp_path):
    dummy_ca = tmp_path / "cert.pem"
    dummy_ca.write_text("dummy", encoding="utf-8")

    class EmptyContext:
        def __init__(self):
            self.check_hostname = True
            self.verify_mode = ssl.CERT_REQUIRED

        def cert_store_stats(self):
            return {"x509_ca": 0}

    class PopulatedContext:
        def __init__(self, cafile):
            self.cafile = cafile
            self.check_hostname = True
            self.verify_mode = ssl.CERT_REQUIRED

        def cert_store_stats(self):
            return {"x509_ca": 120}

    calls = []

    def fake_create_default_context(*, cafile=None):
        calls.append(cafile)
        if cafile is None:
            return EmptyContext()
        return PopulatedContext(cafile)

    monkeypatch.setattr(ssl, "create_default_context", fake_create_default_context)
    monkeypatch.setattr(client_module, "_certifi_ca_path", lambda: str(dummy_ca))

    ctx = _create_tls_context(verify_tls=True)
    assert isinstance(ctx, PopulatedContext)
    assert ctx.cafile == str(dummy_ca)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
    assert calls == [None, str(dummy_ca)]


def test_create_tls_context_respects_verify_tls_false():
    ctx = _create_tls_context(verify_tls=False)
    assert ctx.check_hostname is False
    assert ctx.verify_mode == ssl.CERT_NONE


def test_irc_event_loop_reports_clear_cert_verification_error(monkeypatch):
    lost_reasons = []
    app = SimpleNamespace(
        handle_connection_lost=lambda reason: lost_reasons.append(reason)
    )
    client = IRCApp(
        app=app,
        server_list=[("irc.libera.chat", 6697)],
        nickname="alice",
        realname="Alice",
        use_tls=True,
    )

    def raise_cert_err():
        err = ssl.SSLCertVerificationError(1, "unable to get local issuer certificate")
        err.verify_message = "unable to get local issuer certificate"
        raise err

    monkeypatch.setattr(client, "start", raise_cert_err)
    monkeypatch.setattr(client, "_force_close_socket", lambda: None)

    client._irc_event_loop()

    assert len(lost_reasons) == 1
    assert "TLS certificate verification failed" in lost_reasons[0]
    assert "Verify TLS certificate" in lost_reasons[0]


def test_verify_tls_setting_persists_in_db_and_settings_screen(monkeypatch, tmp_path):
    db_path = tmp_path / "tls.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    monkeypatch.setattr(db_base, "engine", engine)
    monkeypatch.setattr(db_base, "Session", session_factory)
    monkeypatch.setattr(db_module, "Session", session_factory)
    monkeypatch.setattr(
        TextChat, "request_macos_notification_permission", lambda self: None
    )
    monkeypatch.setattr(
        TextChat, "send_macos_notification", lambda self, title, message: None
    )

    async def scenario():
        await db_base.create_table()
        ops = ChannelOperations()

        app = TextChat()
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)

            verify_cb = app.screen.query_one("#verify_tls", Checkbox)
            assert verify_cb.value is True

            app.screen.query_one("#profile_name", Input).value = "Custom ZNC"
            app.screen.query_one(ServerAddress).value = "znc.example.net"
            app.screen.query_one(ServerPort).value = "6697"
            app.screen.query_one(Nickname).value = "alice"
            app.screen.query_one("#use_tls", Checkbox).value = True
            verify_cb.value = False

            save_btn = app.screen.query_one("#save")
            save_btn.scroll_visible(animate=False)
            await pilot.pause()
            await pilot.click("#save")
            await pilot.pause(0.1)

            saved = await ops.get_server_info()
            assert saved is not None
            assert saved.use_tls is True
            assert saved.verify_tls is False

            irc_client = app._make_irc_client(saved, [])
            assert irc_client.verify_tls is False

        await engine.dispose()

    asyncio.run(scenario())

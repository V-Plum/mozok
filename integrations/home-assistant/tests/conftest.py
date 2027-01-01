"""Real Home Assistant, a stand-in Mozok: a small TLS server with the same routes and a certificate of its own."""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import json
import pathlib
import ssl
import sys

from aiohttp import WSCloseCode, web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
COOKIE = "__Host-mozok_session"


def make_certificates(folder: pathlib.Path) -> tuple[str, ssl.SSLContext]:
    """A CA and a server certificate for 127.0.0.1, the way Mozok makes them."""
    now = datetime.datetime.now(datetime.UTC)

    def one(name, issuer, key, signer, ca):
        built = (
            x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
            .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer)])).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=0 if ca else None), critical=True)
        )
        if not ca:
            built = built.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1")), x509.DNSName("localhost")]), critical=False)
        return built.sign(signer, hashes.SHA256())

    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca, leaf = one("Mozok", "Mozok", ca_key, ca_key, True), one("srv", "Mozok", key, ca_key, False)
    pem = ca.public_bytes(serialization.Encoding.PEM).decode()
    file = folder / "leaf.pem"
    file.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        + leaf.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(file)
    return pem, context


class FakeMozok:
    """What the integration may ask, and nothing else."""

    def __init__(self, folder: pathlib.Path) -> None:
        self.ca, self.tls = make_certificates(folder)
        self.uid, self.level, self.elsewhere, self.voice, self.api = "a1b2c3d4e5f60718", "full", False, True, 1
        self.extra: dict = {"ask_level": True}  # what an older Mozok does not say
        self.cookies: list[str | None] = []  # what every request brought along
        self.keys: set[str] = set()
        self.halves = False  # a Mozok that gives the key in two halves
        self.sockets: list[web.WebSocketResponse] = []
        self.calls: list[tuple[str, dict]] = []
        self.muted, self.problems, self.turn = False, ["Old backup"], {"state": "done", "reply": "It is warm.", "error": ""}
        self.port, self.runner, self.n = 0, None, 0

    def _known(self, request) -> bool:
        key = request.cookies.get(COOKIE)
        return key in self.keys and request.headers.get("X-Mozok-Device") == (f"half-{key}" if self.halves else None)

    def state(self) -> dict:
        return {
            "type": "state", "state": "warn", "problems": len(self.problems), "titles": self.problems, "waiting": 1,
            "mute": {"active": self.muted, "until": None}, "level": self.level, "version": "0.3.0", "state_elsewhere": self.elsewhere, "voice": self.voice, **self.extra,
        }

    async def start(self, port: int = 0) -> None:
        @web.middleware
        async def note(request, handler):
            self.cookies.append(request.headers.get("Cookie"))
            return await handler(request)

        app = web.Application(middlewares=[note])

        async def ca(_):
            return web.Response(text=self.ca)

        async def hello(_):
            return web.json_response({"product": "mozok", "name": "srv"})

        async def pair(request):
            body = await request.json()
            self.calls.append(("pair", body))
            if body["code"] != "123456":
                return web.json_response({"error": "The code is wrong."}, status=403)
            self.n += 1
            self.keys.add(f"key{self.n}")
            answer = web.json_response({"level": self.level, **({"device_key": f"half-key{self.n}"} if self.halves and body.get("device_key") is True else {})})
            answer.set_cookie(COOKIE, f"key{self.n}", secure=True, httponly=True, path="/")
            return answer

        def paired(fn):
            async def inner(request):
                if not self._known(request):
                    return web.json_response({"error": "unauthorized"}, status=401)
                return await fn(request)
            return inner

        async def info(_):
            return web.json_response({"api": self.api, "id": self.uid, "name": "srv", "version": "0.3.0", "level": self.level, "state_elsewhere": self.elsewhere, "voice": self.voice})

        async def logout(request):
            self.keys.discard(request.cookies[COOKIE])
            return web.json_response({"ok": True})

        async def mute(request):
            body = await request.json()
            self.calls.append(("mute", body))
            self.muted = body["minutes"] is not None
            return web.json_response({"active": self.muted, "until": None})

        async def ask(request):
            self.calls.append(("ask", await request.json()))
            return web.json_response({"id": "vt_1", "state": "thinking", "reply": "", "error": ""})

        async def turn(_):
            return web.json_response({"id": "vt_1", **self.turn})

        async def events(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            if not self._known(request):
                await ws.close(code=4401)
                return ws
            self.sockets.append(ws)
            await ws.send_json(self.state())
            async for _ in ws:
                pass
            return ws

        app.add_routes([
            web.get("/mozok-ca.crt", ca), web.get("/api/v1/web/hello", hello), web.post("/api/v1/web/pair", pair),
            web.get("/api/v1/ha/info", paired(info)), web.post("/api/v1/web/logout", paired(logout)),
            web.post("/api/v1/notifications/mute", paired(mute)), web.post("/api/v1/voice/turn", paired(ask)),
            web.get("/api/v1/voice/turn/vt_1", paired(turn)), web.get("/api/v1/ha/events", events),
        ])
        self.runner = web.AppRunner(app, shutdown_timeout=0.1)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", port, ssl_context=self.tls)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    async def push(self) -> None:
        for ws in self.sockets:
            if not ws.closed:
                await ws.send_json(self.state())

    async def stop(self, bye: str | None = None, code: int = WSCloseCode.GOING_AWAY) -> None:
        for ws in self.sockets:
            if ws.closed:
                continue
            if bye:
                await ws.send_json({"type": "bye", "state": bye})
            await ws.close(code=code)
        self.sockets.clear()
        await self.runner.cleanup()


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations, socket_enabled):
    """Use custom_components from this folder; the stand-in listens on 127.0.0.1."""


@pytest.fixture
async def mozok(hass, tmp_path):
    """A running stand-in. It lives in the loop of Home Assistant, which counts every loose error as its own: a client
    that refuses the certificate and hangs up is a loose error of the server's side, and exactly what some tests want."""
    count = hass.loop.get_exception_handler()

    def without_hangups(loop, context):
        if not (isinstance(context.get("exception"), ConnectionResetError) and "incoming connection" in str(context.get("message"))):
            count(loop, context)

    hass.loop.set_exception_handler(without_hangups)
    server = FakeMozok(tmp_path)
    await server.start()
    yield server
    await server.stop()


async def until(check, limit: float = 5) -> None:
    """Wait for something that happens in the background."""
    end = asyncio.get_running_loop().time() + limit
    while not check():
        assert asyncio.get_running_loop().time() < end, "did not happen"
        await asyncio.sleep(0.02)

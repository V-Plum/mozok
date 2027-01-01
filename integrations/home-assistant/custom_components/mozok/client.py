"""Talking to Mozok: pairing by code, then requests with this device's own key. Nothing here depends on Home Assistant.

Mozok encrypts its port with a certificate of its own installation. While pairing we read that certificate, the person
compares its short key with the one in the Mozok window, and from then on only a server holding it is trusted.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import ssl
import time
from typing import Any

import aiohttp

COOKIE = "__Host-mozok_session"
DEVICE_KEY = "X-Mozok-Device"  # the second half of the device's key; Mozok on Linux does not accept the cookie alone
CA_PATH = "/mozok-ca.crt"
TIMEOUT = aiohttp.ClientTimeout(total=15)


class MozokError(Exception):
    """Mozok refused; the text is for a person."""


class CannotConnect(MozokError):
    """No answer."""


class NotEncrypted(MozokError):
    """An older Mozok, or something that is not Mozok."""


class WrongServer(MozokError):
    """The certificate is not the one we paired with."""


class NotPaired(MozokError):
    """The key is no longer accepted: revoked, expired, or access is off."""


def _der(pem: str) -> bytes:
    found = re.findall(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", pem, re.S)
    if len(found) != 1:
        raise NotEncrypted("no certificate")
    try:
        return base64.b64decode("".join(found[0].split()), validate=True)
    except ValueError as err:
        raise NotEncrypted("no certificate") from err


def short_key(pem: str) -> str:
    """The first 80 bits of the SHA-256 fingerprint, written the way the Mozok window shows them."""
    text = hashlib.sha256(_der(pem)).hexdigest()[:20].upper()
    return " ".join(text[i : i + 4] for i in range(0, 20, 4))


def trust(pem: str) -> ssl.SSLContext:
    """A context that trusts this one certificate and nothing else. Reads no files, so it is safe in the event loop."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cadata=pem)
    return context


def _blind() -> ssl.SSLContext:
    """Only for reading the certificate itself, before anyone is trusted. No secret goes through it."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def base_url(host: str, port: int) -> str:
    """The address of the Mozok page."""
    return f"https://[{host}]:{port}" if ":" in host else f"https://{host}:{port}"


def cookieless() -> aiohttp.DummyCookieJar:
    """The key travels only in our own header. A shared jar would send it to whoever answers at the same name next time,
    even before the certificate is checked, and to other integrations."""
    return aiohttp.DummyCookieJar()


async def fetch_ca(session: aiohttp.ClientSession, host: str, port: int) -> str:
    """The certificate of the installation, checked to be the one this server really uses."""
    base = base_url(host, port)
    try:
        async with session.get(base + CA_PATH, ssl=_blind(), timeout=TIMEOUT, allow_redirects=False) as answer:
            if answer.status != 200:
                raise NotEncrypted("no certificate")
            pem = (await answer.content.read(20000)).decode("ascii")
        _der(pem)
        async with session.get(base + "/api/v1/web/hello", ssl=trust(pem), timeout=TIMEOUT, allow_redirects=False) as answer:
            hello = json.loads(await answer.content.read(20000))
        if not isinstance(hello, dict) or hello.get("product") != "mozok":
            raise NotEncrypted("not Mozok")
    except (aiohttp.ClientConnectorCertificateError, ssl.SSLError) as err:
        raise WrongServer("certificate") from err
    except aiohttp.ClientSSLError as err:
        raise NotEncrypted("no TLS") from err
    except (aiohttp.ClientError, TimeoutError, OSError) as err:
        raise CannotConnect("no answer") from err
    except (ValueError, UnicodeDecodeError) as err:
        raise NotEncrypted("not Mozok") from err
    return pem


class Client:
    """One paired connection."""

    def __init__(self, session: aiohttp.ClientSession, host: str, port: int, pem: str, token: str = "", lang: str = "en") -> None:
        self._session, self.base, self._ssl, self._token = session, base_url(host, port), trust(pem), token
        self._lang = "uk" if lang.lower().startswith("uk") else "en"

    def _headers(self) -> dict[str, str]:
        out = {"Accept-Language": self._lang}
        if self._token:
            cookie, _, key = self._token.partition(":")
            out["Cookie"] = f"{COOKIE}={cookie}"
            if key:
                out[DEVICE_KEY] = key
        return out

    async def _call(self, method: str, path: str, body: Any = None, timeout: float = 15) -> tuple[Any, aiohttp.ClientResponse]:
        try:
            async with self._session.request(
                method, self.base + path, json=body, headers=self._headers(), ssl=self._ssl, allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as answer:
                raw = await answer.read()
        except (aiohttp.ClientConnectorCertificateError, ssl.SSLCertVerificationError) as err:
            raise WrongServer("certificate") from err
        except (aiohttp.ClientError, TimeoutError, OSError) as err:
            raise CannotConnect("no answer") from err
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
        if answer.status == 401:
            raise NotPaired("unauthorized")
        if answer.status >= 400:
            text = data.get("error") if isinstance(data, dict) else None
            raise MozokError(str(text or f"HTTP {answer.status}"))
        return data, answer

    async def pair(self, code: str, name: str) -> str:
        """Exchange the code from the Mozok window for this device's own key: a cookie and, from a newer Mozok, a second half."""
        data, answer = await self._call("POST", "/api/v1/web/pair", {"code": code, "name": name, "device_key": True})
        cookie = answer.cookies.get(COOKIE)
        if cookie is None or not cookie.value:
            raise NotEncrypted("no key")
        key = data.get("device_key") if isinstance(data, dict) else None
        self._token = f"{cookie.value}:{key}" if isinstance(key, str) and key else cookie.value
        return self._token

    async def proves(self) -> bool:
        """Does the server at this address hold the certificate we trust? Sends no key."""
        try:
            async with self._session.get(self.base + "/api/v1/web/hello", ssl=self._ssl, allow_redirects=False, timeout=TIMEOUT) as answer:
                hello = json.loads(await answer.content.read(20000))
        except (aiohttp.ClientError, ssl.SSLError, TimeoutError, OSError, ValueError):
            return False
        return isinstance(hello, dict) and hello.get("product") == "mozok"

    async def info(self) -> dict[str, Any]:
        """Who answers: install id, name, version, level of this device."""
        data, _ = await self._call("GET", "/api/v1/ha/info")
        return data

    async def leave(self) -> None:
        """Forget this device in Mozok."""
        await self._call("POST", "/api/v1/web/logout", {})

    async def mute(self, minutes: int | None) -> None:
        """None — notifications on; 0 — off until turned on."""
        await self._call("POST", "/api/v1/notifications/mute", {"minutes": minutes})

    async def ask(self, text: str, device: str, limit: float = 240) -> str:
        """Ask the agent and wait for its short answer. Mozok itself gives up sooner: a minute in its queue, two for the answer."""
        turn, _ = await self._call("POST", "/api/v1/voice/turn", {"text": text, "device": device, "speak": False})
        end = time.monotonic() + limit
        while turn.get("state") not in ("done", "failed") and time.monotonic() < end:
            turn, _ = await self._call("GET", f"/api/v1/voice/turn/{turn['id']}?state={turn['state']}&wait=20", timeout=35)
        if turn.get("state") != "done":
            raise MozokError(str(turn.get("error") or "timeout"))
        return str(turn.get("reply") or "")

    async def events(self) -> aiohttp.ClientWebSocketResponse:
        """The live channel: short state, and a goodbye before Mozok stops."""
        try:
            return await self._session.ws_connect(self.base + "/api/v1/ha/events", headers=self._headers(), ssl=self._ssl, heartbeat=25)
        except (aiohttp.ClientConnectorCertificateError, ssl.SSLCertVerificationError) as err:
            raise WrongServer("certificate") from err
        except aiohttp.WSServerHandshakeError as err:
            if err.status in (401, 403):
                raise NotPaired("unauthorized") from err
            raise CannotConnect(f"HTTP {err.status}") from err
        except (aiohttp.ClientError, TimeoutError, OSError) as err:
            raise CannotConnect("no answer") from err

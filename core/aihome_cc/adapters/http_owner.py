"""Власник у браузері (AH-317): вхід за посиланням (працює до входу) і PIN, що відкриває зміни. Самі правила — в owner_access.py."""
from __future__ import annotations
import secrets

from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from .. import i18n
from ..facade import ServiceFacade
from ..owner_access import BAD_PIN, OwnerError
from ..web_access import WebAccessError
from .http_base import DISK_FAILED, _Json

TLS_ONLY = "Власник входить лише шифрованим з'єднанням: адреса має починатися з https."


def device_routes(facade: ServiceFacade, g) -> list:
    async def enter(r):
        """{"secret", "name"} — секрет із посилання, у відповідь квиток і цифри для звірки; {"ticket"} — що відповіли в консолі."""
        owner, lang = getattr(facade, "owner", None), g.lang_of(r)
        if owner is None:
            return _Json({"error": "немає"}, status_code=404)
        if not g.is_tls(r):
            return _Json({"error": i18n.tr(TLS_ONLY, lang)}, status_code=400)
        body = await g._body(r)
        try:
            if isinstance(body.get("secret"), str):
                return _Json(await run_in_threadpool(owner.claim, body["secret"], body.get("name", ""), g.client_ip(r), r.headers.get("user-agent", "")))
            key = secrets.token_urlsafe(32)
            before = g.session_of(r)
            got = await run_in_threadpool(owner.take, str(body.get("ticket", "")), key, before and before["id"])
            if got is None:
                return _Json({"state": "wait"})
            tok, sess = got
        except WebAccessError as e:
            return _Json({"error": i18n.tr(str(e), lang)}, status_code=403)
        except OSError:
            return _Json({"error": i18n.tr(DISK_FAILED, lang)}, status_code=503)
        facade.journal.add("web:" + sess["name"], "web.owner", True, f"Увійшов власник: «{sess['name']}» ({sess['ip']})")
        if sess.get("instead"):
            facade.journal.add("web:" + sess["name"], "web.session", True, f"Пристрій «{sess['instead']}» відкликано")
        resp = _Json({"state": "in", "device_key": key})
        g.give_key(resp, tok, True)
        return resp

    async def pin(r):
        """{"pin"} — відкрити цьому сеансу права власника: у відповідь ключ, із ним приходять зміни. {"close": true} — закрити."""
        if not r.state.owner:
            return g.local_only(r)
        owner, body = facade.owner, await g._body(r)
        if body.get("close") is True:
            owner.close(r.state.session)
            return _Json({"ok": True})
        try:
            key = await run_in_threadpool(owner.unlock, r.state.session, str(body.get("pin") or ""))
        except OwnerError as e:
            if str(e) == BAD_PIN:                # відмови на паузі журнал не заповнюють
                facade.journal.add(r.state.actor, "web.owner", False, "PIN власника не підійшов")
            return _Json({"error": str(e), "code": "bad_pin", "wait": e.wait}, status_code=403)
        except WebAccessError as e:
            return _Json({"error": str(e)}, status_code=403)
        except OSError:
            return _Json({"error": DISK_FAILED}, status_code=503)
        facade.journal.add(r.state.actor, "web.owner", True, "Права власника відкрито PIN-ом")
        return _Json({"key": key})

    return [Route("/api/v1/web/owner", enter, methods=["POST"]), Route("/api/v1/web/owner/pin", g.v1(pin), methods=["POST"])]

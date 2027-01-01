"""Вхід власника з браузера (AH-317): маршрути мережевого порту, які працюють до входу. Самі правила — в owner_access.py."""
from __future__ import annotations
import secrets

from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from .. import i18n
from ..facade import ServiceFacade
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
            got = await run_in_threadpool(owner.take, str(body.get("ticket", "")), key)
            if got is None:
                return _Json({"state": "wait"})
            tok, sess = got
            before = g.session_of(r)              # цей браузер уже був пристроєм: новий сеанс заступає старий
            if before is not None:
                try:
                    await run_in_threadpool(facade.web.revoke, before["id"])
                except (WebAccessError, OSError, KeyError):      # новий уже діє, і ключ від нього треба віддати
                    pass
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

    return [Route("/api/v1/web/owner", enter, methods=["POST"])]

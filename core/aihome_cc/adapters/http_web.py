"""Доступ із мережі (AH-163): керування ним із вікна застосунку і маршрути самого пристрою."""
from __future__ import annotations
import asyncio
import hashlib
import secrets
import socket

from starlette.concurrency import run_in_threadpool
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from .. import discovery, i18n, web_tls
from ..facade import ServiceFacade
from ..web_access import WebAccessError
from .http_base import COOKIE, DISK_FAILED, LEVEL_TEXT, _Json


def routes(facade: ServiceFacade, g) -> list:
    lang_of, v1, web = g.lang_of, g.v1, g.web

    # ---- доступ із мережі: керування (лише вікно застосунку) ----
    async def web_get(r):
        got = await run_in_threadpool(web.describe)
        if not g.sees_codes(r):      # код під'єднання — це вже право, а не стан
            got["code"] = None
        return _Json(got)

    async def web_set(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        enabled, port = body.get("enabled"), body.get("port")
        if g.lan and (body.get("plain") is True or port is not None):      # власник у браузері (AH-317): з'єднання, яким він сам іде, так не міняють
            return _Json({"error": "Порт і з'єднання без шифрування з браузера не змінюються."}, status_code=400)
        if body.get("accept") in ("sessions", "settings", "tls"):      # «змінено не через Mozok» прочитано: лишити, як є зараз (AH-287)
            try:
                await run_in_threadpool(web.accept, body["accept"])
            except WebAccessError as e:
                return _Json({"error": str(e)}, status_code=400)
            except OSError:
                return _Json({"error": i18n.tr(DISK_FAILED, lang_of(r))}, status_code=503)
            facade.journal.add(r.state.actor, "web.unsigned", True, "Файл доступу з мережі, змінений не через Mozok, переглянуто: " +
                               {"sessions": "перелік пристроїв почато заново", "settings": "доступ лишається вимкненим",
                                "tls": "без шифрування не приймаємо"}[body["accept"]])
            return _Json(await run_in_threadpool(web.describe))
        if isinstance(body.get("plain"), bool) or body.get("renew_tls") is True:      # шифрування (AH-187)
            tls = getattr(web, "tls", None)
            if tls is None:
                return _Json({"error": "немає TLS"}, status_code=400)
            plain = body.get("plain")
            try:
                await run_in_threadpool(tls.set_plain, plain) if isinstance(plain, bool) else await run_in_threadpool(tls.ensure, True)
            except web_tls.TlsError as e:
                return _Json({"error": str(e)}, status_code=400)
            except OSError:
                return _Json({"error": DISK_FAILED}, status_code=503)
            if isinstance(plain, bool):
                facade.journal.add(r.state.actor, "web.tls", True,
                                   "Доступ із мережі: з'єднання без шифрування дозволено" if plain else "Доступ із мережі: приймаються лише зашифровані з'єднання")
            await asyncio.sleep(1.3)
            return _Json(await run_in_threadpool(web.describe))
        if not isinstance(enabled, bool) and port is None:
            return _Json({"error": "enabled або port"}, status_code=400)
        try:
            await run_in_threadpool(web.configure, enabled if isinstance(enabled, bool) else None, port)
        except WebAccessError as e:
            return _Json({"error": str(e)}, status_code=400)
        except OSError:
            return _Json({"error": DISK_FAILED}, status_code=503)
        if isinstance(enabled, bool):
            facade.journal.add(r.state.actor, "web.access", True,
                               "Доступ із мережі ввімкнено" if enabled else "Доступ із мережі вимкнено")
        if port is not None:
            facade.journal.add(r.state.actor, "web.access", True, f"Порт доступу з мережі: {port}")
        await asyncio.sleep(1.3)      # дати мережевому порту піднятись або закритись
        return _Json(await run_in_threadpool(web.describe))

    async def web_code(r):
        """{"level": "view"|"act"|"full"} — рівень пристрою, який увійде з цим кодом; без нього — той, що пропонує вікно."""
        try:
            body = await r.json()
        except ValueError:
            body = {}
        try:
            await run_in_threadpool(web.new_code, body.get("level") if isinstance(body, dict) else None)
        except WebAccessError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(await run_in_threadpool(web.describe))

    async def web_session(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        sid = r.path_params["session_id"]
        try:
            if body.get("revoke"):
                name = await run_in_threadpool(web.revoke, sid)
                facade.journal.add(r.state.actor, "web.session", True, f"Пристрій «{name}» відкликано")
            elif isinstance(body.get("level"), str):
                name = await run_in_threadpool(web.set_level, sid, body["level"])
                facade.journal.add(r.state.actor, "web.session", True, f"Пристрій «{name}»: " + LEVEL_TEXT[body["level"]])
            elif isinstance(body.get("can_act"), bool):      # вікно старішої версії
                name = await run_in_threadpool(web.set_can_act, sid, body["can_act"])
                facade.journal.add(r.state.actor, "web.session", True, f"Пристрій «{name}»: " + LEVEL_TEXT["full" if body["can_act"] else "view"])
            else:
                return _Json({"error": "revoke або level"}, status_code=400)
        except KeyError:
            return _Json({"error": "unknown session"}, status_code=404)
        except WebAccessError as e:
            return _Json({"error": str(e)}, status_code=400)
        except OSError:
            return _Json({"error": DISK_FAILED}, status_code=503)
        return _Json(await run_in_threadpool(web.describe))

    return [
        Route("/api/v1/web", v1(web_get, "local"), methods=["GET"]),
        Route("/api/v1/web", v1(web_set, "local"), methods=["POST"]),
        Route("/api/v1/web/code", v1(web_code, "local"), methods=["POST"]),
        Route("/api/v1/web/sessions/{session_id}", v1(web_session, "local"), methods=["POST"]),
    ]


def device_routes(facade: ServiceFacade, g) -> list:
    client_ip, drop_key, give_key, is_tls, lang_of, session_key = g.client_ip, g.drop_key, g.give_key, g.is_tls, g.lang_of, g.session_key
    session_of, static_dir, web = g.session_of, g.static_dir, g.web

    # ---- доступ із мережі: сам пристрій ----
    async def web_pair(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        lang = lang_of(r)
        # Друга половина ключа (AH-317) — тому, хто вміє її надсилати. Без шифрування її не даємо: сховище сторінки http не
        # переходить на https, і пристрій від'єднався б; там, де вона обов'язкова, даємо завжди.
        key = secrets.token_urlsafe(32) if body.get("device_key") is True and (is_tls(r) or web.need_key) else ""
        try:
            tok, sess = await run_in_threadpool(
                web.pair, str(body.get("code", "")), body.get("name", ""), client_ip(r),
                r.headers.get("user-agent", ""), key)
        except WebAccessError as e:
            return _Json({"error": i18n.tr(str(e), lang)}, status_code=403)
        except OSError:                  # код лишається чинним: пристрій спробує ще раз
            return _Json({"error": i18n.tr(DISK_FAILED, lang)}, status_code=503)
        facade.journal.add("web:" + sess["name"], "web.session", True,
                           f"Під'єднано пристрій «{sess['name']}» ({sess['ip']}): {LEVEL_TEXT[sess['level']]}")
        if sess.get("instead"):
            facade.journal.add("web:" + sess["name"], "web.session", True, f"Пристрій «{sess['instead']}» відкликано")
        resp = _Json({"name": sess["name"], "can_act": sess["can_act"], "level": sess["level"], **({"device_key": key} if key else {})})
        give_key(resp, tok, is_tls(r))
        return resp

    def ui_id() -> str:
        """Яку збірку інтерфейсу роздаємо: відкрита сторінка бачить, що її оновлено, і перечитується."""
        try:
            return hashlib.sha256((static_dir / "index.html").read_bytes()).hexdigest()[:12] if static_dir else ""
        except OSError:
            return ""

    async def web_hello(_r):
        tls = getattr(web, "tls", None)
        return _Json(discovery.hello(await run_in_threadpool(ui_id), tls is not None and tls.context is not None, getattr(web, "plain_ok", True))
                     | ({"owner": True} if getattr(facade, "owner", None) is not None else {}))     # без входу: лише назва комп'ютера й чи входить тут власник браузером

    async def web_ca(_r):
        """Кореневий сертифікат установки: пристрій, на який його додано, не попереджає про з'єднання."""
        tls = getattr(web, "tls", None)
        pem = tls.ca_pem() if tls is not None else None      # PEM: його приймають і телефони, і Windows, і NODE_EXTRA_CA_CERTS
        if pem is None:
            return PlainTextResponse("404", status_code=404)
        return Response(pem, media_type="application/x-x509-ca-cert", headers={"content-disposition": 'attachment; filename="mozok-ca.crt"', "cache-control": "no-store"})

    async def web_me(r):
        sess = session_of(r)
        if sess is None:
            return _Json({"error": "unauthorized"}, status_code=401)
        resp = _Json({"name": sess["name"], "can_act": sess["can_act"], "level": sess["level"], "host": socket.gethostname(),
                      "owner": bool(sess.get("owner")) and getattr(facade, "owner", None) is not None})
        if is_tls(r) and not web.plain_ok and session_key(r) == r.cookies.get(COOKIE):
            # Ключ, що досі ходив мережею відкрито, могли підслухати: доки HTTP вимкнено, міняємо його на новий.
            fresh = await run_in_threadpool(web.rotate, r.cookies[COOKIE])
            if fresh:      # старий cookie лишається, доки пристрій не прийде з новим: відповідь може загубитись
                give_key(resp, fresh, True)
        elif is_tls(r) and not web.plain_ok and r.cookies.get(COOKIE) and not web.pending(sess["id"]):
            resp.delete_cookie(COOKIE, path="/")
        return resp

    async def web_logout(r):
        tok = session_key(r)
        sess = session_of(r)
        if sess is not None:
            try:
                await run_in_threadpool(web.revoke_token, tok)
            except (OSError, WebAccessError):
                return _Json({"error": i18n.tr(DISK_FAILED, lang_of(r))}, status_code=503)
            facade.journal.add("web:" + sess["name"], "web.session", True,
                               f"Пристрій «{sess['name']}» від'єднався сам")
        resp = _Json({"ok": True})
        drop_key(resp)
        return resp

    return [
        Route("/api/v1/web/pair", web_pair, methods=["POST"]),
        Route("/api/v1/web/hello", web_hello, methods=["GET"]),
        Route(web_tls.CA_PATH, web_ca, methods=["GET"]),
        Route("/api/v1/web/me", web_me),
        Route("/api/v1/web/logout", web_logout, methods=["POST"]),
    ]

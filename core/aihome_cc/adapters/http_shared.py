"""Спільне для всіх розділів API: хто питає, що йому можна (v1, v0), якою мовою й у якому обсязі відповісти.

Самі перевірки доступу живуть тут, звичайні маршрути проходять їх у v1 і v0. Але дехто застосовує їх сам, і переглядати треба й там:
обидва WebSocket (події — http_overview, термінал — http_agents), вимкнення ядра, запит дозволу від агента, /mcp із власним ключем."""
from __future__ import annotations
import hmac
import math
import pathlib
import types
import time

from .. import OWNER_KEY, i18n, owner as owner_mod, state as state_mod
from ..facade import ServiceFacade
from ..home import link
from ..web_access import joined
from .http_base import (ASK_ONLY, COOKIE, COOKIE_AGE, COOKIE_TLS, DEVICE_KEY, LOCAL_ONLY, NEED_PIN, NO_AGENTS, OPEN_READ_DAYS, OWNER_DEVICE, OWNER_ONLY, OWNER_OPEN, POLL, VIEW_ONLY, WS_NAME, _Json,
                        agents_off, agent_path)


def shared(facade: ServiceFacade, token: str, lan: bool, static_dir: pathlib.Path | None, owner: str | None, open_read: float, log) -> types.SimpleNamespace:
    """lan, owner, open_read — див. build_app у http_api.py."""
    verifier = owner_mod.Verifier(OWNER_KEY if owner is None else owner, "core", shut=owner is None and owner_mod.closed(OWNER_KEY))
    web = facade.web

    def authed(conn) -> bool:
        got = conn.headers.get("authorization", "")
        got = got[7:] if got.lower().startswith("bearer ") else conn.query_params.get("token", "")
        return hmac.compare_digest(got.encode(), token.encode())

    async def owner_ok(request) -> bool:
        if not verifier.key:
            return not verifier.shut
        stamp = request.headers.get(owner_mod.HEADER)
        if not verifier.plausible(stamp):          # без схожого на підпис заголовка тіло в пам'ять не читаємо
            return False
        body = b"" if request.method in ("GET", "HEAD") else await request.body()   # тіло лишається й обробникові
        return verifier.check(stamp, request.method, owner_mod.target_of(request.scope), body)

    def owner_ok_ws(ws) -> bool:
        """Канал підписується в адресі (заголовків сторінка для WebSocket задати не може): лише шлях, без параметрів."""
        return verifier.check(ws.query_params.get("sign"), "GET", ws.scope.get("path", ""))

    def client_ip(conn) -> str:
        return conn.client.host if conn.client else ""

    def session_of(conn) -> dict | None:
        if not is_tls(conn) and not getattr(web, "plain_ok", True):      # HTTP заборонили: відкритий раніше канал теж більше не діє (AH-339)
            return None
        return web.auth(session_key(conn), client_ip(conn), is_tls(conn))

    def is_tls(conn) -> bool:
        return conn.url.scheme in ("https", "wss")

    def session_key(conn) -> str:
        """Ключ сеансу: cookie разом із другою половиною, яку надсилає сторінка (AH-317). Діє й cookie сама — для пристроїв,
        під'єднаних раніше, — а в шифрованому каналі й та, яку видано без шифрування: пристрій, що перейшов на https,
        лишається під'єднаним."""
        page = page_key(conn)
        ways = [k for c in ((conn.cookies.get(COOKIE_TLS, "") if is_tls(conn) else ""), conn.cookies.get(COOKIE, "")) if c
                for k in ((joined(c, page), c) if page else (c,))]
        return next((k for k in ways[:-1] if web.auth(k, client_ip(conn)) is not None), ways[-1]) if ways else ""

    def page_key(conn) -> str:
        """Друга половина ключа: заголовок, а у WebSocket зі сторінки — другий у переліку протоколів."""
        offered = conn.scope.get("subprotocols") or []
        return conn.headers.get(DEVICE_KEY, "") or (offered[1] if len(offered) == 2 and offered[0] == WS_NAME else "")

    async def greet(ws) -> None:
        """Прийняти WebSocket. Сторінка, що запропонувала протоколи, чекає на один із них; ключа у відповідь не шлемо."""
        await ws.accept(subprotocol=WS_NAME if WS_NAME in (ws.scope.get("subprotocols") or []) else None)

    def give_key(resp, tok: str, secure: bool) -> None:
        resp.set_cookie(COOKIE_TLS if secure else COOKIE, tok, max_age=COOKIE_AGE, httponly=True, samesite="strict", path="/", secure=secure)

    def drop_key(resp) -> None:
        resp.delete_cookie(COOKIE_TLS, path="/", secure=True, httponly=True, samesite="strict")
        resp.delete_cookie(COOKIE, path="/")

    def deny(text: str, code: str):
        return _Json({"error": text, "code": code}, status_code=403)

    def lang_of(conn) -> str:
        return i18n.pick(conn.headers.get("accept-language"), conn.query_params.get("lang"))

    def level_of(r) -> str:
        """Рівень того, хто питає: для вікна на самій машині — повний."""
        return getattr(r.state, "level", "full")

    def state_for(r) -> dict:
        """Огляд для того, хто питає: пристрій без повного рівня отримує його без розмов агентів."""
        return state_mod.trim(state_mod.build(facade), level_of(r))

    def local_only(r):
        """Відмова тому, хто не власник за своїм вікном; None — можна. Там, де вікна застосунку немає (AH-317), його заступає
        пристрій власника: дивитись йому можна завжди, змінювати — доки відкрито PIN-ом. Дію, доступну іншим лише частково,
        обробник перевіряє цим самим викликом."""
        if not lan:
            return None
        if not getattr(r.state, "owner", False):
            return deny(i18n.tr(LOCAL_ONLY if getattr(facade, "owner", None) is None else OWNER_DEVICE, lang_of(r)), "local_only")
        if r.method in ("GET", "HEAD") or facade.owner.opened(r.state.session, r.headers.get(OWNER_OPEN, ""), use=POLL not in r.headers):
            return None
        return deny(i18n.tr(NEED_PIN, lang_of(r)), "pin")

    def sees_codes(r) -> bool:
        """Чи показувати одноразові коди (під'єднати пристрій, бота): хто бачить код, той може ним скористатись. Вікно — так,
        власник у браузері — доки права відкрито."""
        return not lan or bool(getattr(r.state, "owner", False)) and facade.owner.opened(r.state.session, r.headers.get(OWNER_OPEN, ""), use=False)

    def hide_code(r, got: dict) -> dict:
        """Стан під'єднання бота: код — лише тому, хто має право його бачити; сам факт, що на нього чекають, видно всім."""
        return got if not got.get("pair") or sees_codes(r) else {**got, "pair": {**got["pair"], "code": ""}}

    def v1(handler, need: str = "read", unsigned: bool = False):
        """need: read — будь-який під'єднаний; act — пристрій із дозволом на дії;
        agents — пристрій із повним рівнем: розмови, доручення й термінал агентів (AH-257); agents-read — те саме для
        читання (чужі розмови «перегляду» не показуємо; для вікна це звичайне читання);
        ask — запитання до агента: повний рівень і рівень «запитання» (AH-325). Останньому закрито все інше, і читання теж:
        новий маршрут без цієї позначки він не отримає;
        local — лише вікно застосунку на самому комп'ютері або пристрій власника (local_only). unsigned — обробник сам вирішує, коли потрібен
        підпис власника (лише перезапуск ядра)."""
        async def wrapped(request):
            if lan:
                sess = session_of(request)
                if sess is None:
                    return _Json({"error": "unauthorized"}, status_code=401)
                lang = lang_of(request)
                request.state.owner = bool(sess.get("owner")) and getattr(facade, "owner", None) is not None
                request.state.session = sess["id"]
                if need == "local" and (no := local_only(request)) is not None:
                    return no
                if sess["level"] == "ask" and need != "ask":
                    return deny(i18n.tr(ASK_ONLY, lang), "ask_only")
                need_now = "agents" if need == "ask" and sess["level"] != "ask" else need
                if need_now in ("act", "agents") and not sess["can_act"]:
                    return deny(i18n.tr(VIEW_ONLY, lang), "view_only")
                if need_now in ("agents", "agents-read") and not sess["agents"]:
                    return deny(i18n.tr(NO_AGENTS, lang), "no_agents")
                request.state.actor = "web:" + sess["name"]
                request.state.level = sess["level"]
            else:
                if not authed(request):
                    return _Json({"error": "unauthorized"}, status_code=401)
                if ((need not in ("read", "agents-read") or request.method not in ("GET", "HEAD")) and not unsigned
                        and not await owner_ok(request)):
                    return deny(i18n.tr(OWNER_ONLY, lang_of(request)), "owner_key")
                request.state.actor = "ui"
            if not getattr(facade, "agents_on", True) and agent_path(request.url.path, request.method):
                return deny(i18n.tr(agents_off(facade), lang_of(request)), "agents_off")
            resp = await handler(request)
            lang = lang_of(request)
            if lang != "uk" and isinstance(resp, _Json) and resp.raw is not None:
                return _Json(i18n.localize(resp.raw, lang), status_code=resp.status_code)
            return resp
        return wrapped

    # ---- v0 (сумісність) ----
    # Стан дому й поведінка мешканців — лише з токеном (оболонки або агентів): без нього їх читала б будь-яка
    # програма на комп'ютері (AH-255). /health лишається відкритим: це лише «живий».
    warned: dict[str, float] = {}
    if not (isinstance(open_read, (int, float)) and math.isfinite(open_read) and open_read <= time.time() + OPEN_READ_DAYS * 86400 + 300):
        open_read = 0.0                                  # довший за тиждень чи не число — періоду немає

    def v0(handler):
        async def wrapped(request):
            if not (authed(request) or agent_authed(request)):
                if not (time.time() < open_read):        # саме так: усе, що не «ще триває», — відмова
                    return _Json({"error": "unauthorized", "hint": "Потрібен токен агентів (Authorization: Bearer …, файл state/agent_token)."},
                                 status_code=401)
                path = request.url.path                  # перехідний період: пропускаємо, але кажемо про це
                if time.time() - warned.get(path, 0) > 86400:      # раз на добу на маршрут
                    warned[path] = time.time()
                    text = (f"Запит {path} без токена: після {time.strftime('%d.%m.%Y', time.localtime(open_read))} такі запити "
                            "отримають відмову. Перезапустіть сесію агента, яка його надсилає (у неї старий сервер MCP).")
                    if log is not None:
                        log.warning(text)
                    journal = getattr(facade, "journal", None)
                    if journal is not None:
                        journal.add("ядро", "api.open_read", False, text)
            return await handler(request)
        return wrapped

    def _chat_err(e):
        return _Json({"error": str(e)}, status_code=400)

    # ---- агенти через MCP: окремий токен — маршрути агентів і читання v0; схвалити ним нічого не можна ----
    def agent_authed(r) -> bool:
        from ..agent_gateway import load_agent_token
        got = r.headers.get("authorization", "")
        got = got[7:] if got.lower().startswith("bearer ") else ""
        return bool(got) and hmac.compare_digest(got.encode(), load_agent_token().encode())

    # ---- що є в цьому встановленні ----
    def features() -> dict:
        """Що є в цьому встановленні: сторінки й кнопки без підтримки інтерфейс не показує."""
        from .. import paths
        from ..extensions import ext
        eng = facade._engine_objs
        return {"home": link.configured(), "supervisor": link.supervisor(), "collector": "collector" in eng, "jarvis": ext.helper is not None or facade.assistant.ready(), "setup": facade.setup.active(),
                "agents": bool(getattr(facade, "agents_shown", False) or getattr(facade, "agents_on", True)),     # shown — демо з вигаданим агентом (AH-284)
                "demo": bool(getattr(facade, "agents_shown", False)),      # у демо термінали й розбір приміток нічого не роблять: вікно їх не показує
                "helper": facade.agents.helper_name() if facade.agents else None,
                "model": (paths.house("house-model", "structure", "areas")).is_dir(),
                "network": bool(getattr(facade, "network", None) and facade.network.configured()),
                "backups": facade.backups is not None, "jobs": bool(facade.jobs and facade.jobs.list())}

    async def _body(r) -> dict:
        try:
            b = await r.json()
        except ValueError:
            b = {}
        return b if isinstance(b, dict) else {}

    return types.SimpleNamespace(
        lan=lan, token=token, static_dir=static_dir, log=log, web=web, verifier=verifier,
        authed=authed, owner_ok=owner_ok, owner_ok_ws=owner_ok_ws, client_ip=client_ip, session_of=session_of, greet=greet,
        is_tls=is_tls, session_key=session_key, give_key=give_key, drop_key=drop_key, deny=deny,
        lang_of=lang_of, level_of=level_of, state_for=state_for, local_only=local_only, sees_codes=sees_codes, hide_code=hide_code, v1=v1, v0=v0,
        agent_authed=agent_authed, _body=_body, _chat_err=_chat_err, features=features)

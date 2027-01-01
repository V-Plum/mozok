"""Мережа (AH-181) і нагляд за безпекою (AH-204)."""
from __future__ import annotations
from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from ..facade import ServiceFacade
from .http_base import _Json


def routes(facade: ServiceFacade, g) -> list:
    _body, features, v1 = g._body, g.features, g.v1

    # ---- мережа (AH-181) ----
    async def _net(fn, *a):
        from ..network_error import NetError
        from ..routers import RouterError
        try:
            return _Json(await run_in_threadpool(fn, *a))
        except (NetError, RouterError) as e:
            return _Json({"error": str(e)}, status_code=400)

    async def network_get(_r):
        return await _net(facade.network.describe)

    async def network_client(r):
        try:
            days = max(1.0, min(float(r.query_params.get("days", 3)), 14.0))
        except ValueError:
            days = 3.0
        return await _net(facade.network.diagnose, r.query_params.get("id", ""), days)

    async def network_find(_r):
        return await _net(lambda: {"found": facade.network.find()})

    async def network_set(r):
        """{"type","url","user","password"?,"id"?} або {"forget": id}. Лише з вікна: пароль іде у сховище Windows і назад не повертається."""
        b = await _body(r)

        def go():
            if b.get("forget"):
                name = facade.network.forget(str(b["forget"]))
                facade.journal.add(r.state.actor, "net.connect", True, f"Роутер «{name}» від'єднано")
            else:
                rec = facade.network.connect(str(b.get("type") or ""), str(b.get("url") or ""), str(b.get("user") or "").strip(),
                                             b.get("password") if isinstance(b.get("password"), str) else None, str(b["id"]) if b.get("id") else None)
                facade.journal.add(r.state.actor, "net.connect", True, f"Під'єднано роутер «{rec['name']}»")
            return {**facade.network.describe(), "features": features()}
        return await _net(go)

    async def network_reconnect(r):
        b = await _body(r)

        def go():
            clean = facade.network.plan("net_client_reconnect", {"client": str(b.get("client") or "")})[0]
            return {"result": facade.network.execute("net_client_reconnect", clean, r.state.actor)}
        return await _net(go)

    async def network_ignore(r):
        """«Обриви цього пристрою — не проблема» (AH-245): {"client", "ignore": bool, "comment"}; пояснення бачать і люди, і агенти."""
        b = await _body(r)
        on, comment = b.get("ignore", True), b.get("comment", "")
        if not isinstance(on, bool):
            return _Json({"error": "Параметр «ignore» — true або false."}, status_code=400)
        if not isinstance(comment, str):
            return _Json({"error": "Пояснення має бути текстом."}, status_code=400)

        def go():
            row = facade.network.ignore(str(b.get("client") or ""), on, comment, r.state.actor)
            # саме пояснення в журнал не йде: журнал перекладається, а текст людини перекладати не можна — воно є в картці
            facade.journal.add(r.state.actor, "network.ignore", True, f"Мережа: обриви «{row['name']}» більше не вважаються проблемою" if on else f"Мережа: «{row['name']}» знову під наглядом")
            return facade.network.describe()
        return await _net(go)

    async def security_get(_r):
        """Вартовий безпеки дому (AH-204): знахідки й те, чого перевірити не вдалося. Лише читання."""
        sec = getattr(facade, "security", None)
        return _Json(await run_in_threadpool(sec.describe) if sec else {"findings": [], "gaps": [], "at": None, "new": 0, "settle_days": 0})

    async def security_known(r):
        """«Знаю цей пристрій»: {"device": mac | "all"}. Нічого не блокує й не дозволяє — лише прибирає знахідку."""
        from ..security import SecurityError
        b = await _body(r)
        try:
            return _Json(await run_in_threadpool(facade.security.know, str(b.get("device") or ""), r.state.actor))
        except SecurityError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def network_restart(r):
        """Перезапуск точки чи комутатора: {"router","device"}; лише з вікна, після введення назви."""
        b = await _body(r)
        return await _net(lambda: {"result": facade.network.restart_device(str(b.get("router") or ""), str(b.get("device") or ""), r.state.actor)})

    return [
        Route("/api/v1/network", v1(network_get), methods=["GET"]),
        Route("/api/v1/network", v1(network_set, "local"), methods=["POST"]),
        Route("/api/v1/network/client", v1(network_client), methods=["GET"]),
        Route("/api/v1/network/find", v1(network_find, "local"), methods=["POST"]),
        Route("/api/v1/network/reconnect", v1(network_reconnect, "act"), methods=["POST"]),
        Route("/api/v1/network/restart", v1(network_restart, "local"), methods=["POST"]),
        Route("/api/v1/network/ignore", v1(network_ignore, "act"), methods=["POST"]),
        Route("/api/v1/security", v1(security_get), methods=["GET"]),
        Route("/api/v1/security/known", v1(security_known, "act"), methods=["POST"]),
    ]

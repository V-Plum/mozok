"""Сторонні сервери MCP агентів: /api/v1/mcp (AH-165, для Codex — AH-346).

Кожного агента питають окремо (`?agent=claude|codex`): той, чий сервер завис, не має гальмувати іншого; `quick=1` — без стану самих серверів. Зміна теж називає агента
(`agent`: claude, codex, а при додаванні ще й both) і відповідає переліком лише тих, кого зачепила, — {"claude": …, "codex": …} — одразу,
не питаючи самих серверів. Без `agent` відповідь така, як до Codex: сервери Claude Code на верхньому рівні."""
from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from ..facade import ServiceFacade
from ..mcp_servers import McpError
from .http_base import _Json

_ACTS = {"remove": "Вилучено сервер MCP «{n}»", "login": "Вхід на сервер MCP «{n}»", "logout": "Вихід із сервера MCP «{n}»"}


def routes(facade: ServiceFacade, g) -> list:
    v1 = g.v1
    regs = lambda: {"claude": facade.mcp, "codex": facade.mcp_codex}      # noqa: E731 — реєстри ставить ядро пізніше за маршрути
    words = lambda who: "" if who == "claude" else " (Codex)"             # noqa: E731

    def safe(who: str, read) -> dict:
        """Перелік одного агента. Біда з ним — поле `error`, а не відмова: зміна перед цим могла й вдатися."""
        reg = regs()[who]
        try:
            return dict(read(reg), agent=who, error="")
        except Exception as e:      # noqa: BLE001 — чужий CLI міг відповісти будь-чим
            if not isinstance(e, McpError):
                reg.log.warning("mcp: перелік %s: %r", who, e)
            return {"agent": who, "available": True, "servers": [], "checked": None, "transports": list(reg.TRANSPORTS), "scopes": list(reg.SCOPES),
                    "cwd": reg.cwd, "error": str(e) if isinstance(e, McpError) else f"Перелік серверів {reg.NAME} прочитати не вдалося; подробиці — в журналі."}

    async def get(r):
        who = r.query_params.get("agent")
        if who not in (None, "claude", "codex"):
            return _Json({"error": "agent: claude або codex"}, status_code=400)
        got = await run_in_threadpool(safe, who or "claude", lambda reg: reg.quick() if r.query_params.get("quick") == "1" else reg.list(r.query_params.get("refresh") == "1"))
        return _Json(got, status_code=502 if got["error"] and who is None else 200)      # старе вікно поля error не знає

    def add(body: dict, whom: list[str], actor: str) -> None:
        done = []
        if len(whom) > 1:                  # назва зайнята в когось одного — не додаємо нікому
            for who in whom:
                try:
                    regs()[who].free(str(body.get("name") or "").strip())
                except McpError as e:
                    raise McpError(f"{regs()[who].NAME}: {e}") from e
        for who in whom:
            try:
                got = regs()[who].add(dict(body, scope="user") if who == "codex" and len(whom) > 1 else body)
            except McpError as e:
                if not done:
                    raise McpError(f"{regs()[who].NAME}: {e}" if len(whom) > 1 else str(e)) from e
                raise McpError(f"Для Claude Code сервер додано, а для Codex — ні: {e}") from e
            done.append(who)
            facade.journal.add(actor, "mcp.add", True, f"Додано сервер MCP «{got['name']}»{words(who)}")

    async def post(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        name, agent, actor = r.path_params.get("name"), body.get("agent") or "claude", r.state.actor
        if agent not in ("claude", "codex") and not (agent == "both" and name is None):
            return _Json({"error": "agent: claude або codex"}, status_code=400)
        whom = ["claude", "codex"] if agent == "both" else [agent]
        reg = regs()[whom[0]]
        try:
            if name is None:
                await run_in_threadpool(add, body, whom, actor)
            elif act := next((a for a in _ACTS if body.get(a)), None):
                await run_in_threadpool(getattr(reg, act), name)
                facade.journal.add(actor, f"mcp.{act}", True, _ACTS[act].format(n=name) + words(agent))
            elif isinstance(body.get("update"), dict):
                done = await run_in_threadpool(reg.update, name, body["update"])
                if done["changed"]:
                    facade.journal.add(actor, "mcp.update", True, f"Змінено сервер MCP «{name}»{words(agent)}")
            else:
                return _Json({"error": "remove, login, logout або update"}, status_code=400)
        except McpError as e:
            return _Json({"error": str(e)}, status_code=400)
        if "agent" not in body:
            got = await run_in_threadpool(safe, "claude", lambda reg: reg.list(not body.get("login")))
            return _Json(got, status_code=400 if got["error"] else 200)
        return _Json({who: await run_in_threadpool(safe, who, lambda reg: reg.quick()) for who in whom})

    return [
        Route("/api/v1/mcp", v1(get, "agents-read"), methods=["GET"]),
        Route("/api/v1/mcp", v1(post, "agents"), methods=["POST"]),
        Route("/api/v1/mcp/{name:path}", v1(post, "agents"), methods=["POST"]),
    ]

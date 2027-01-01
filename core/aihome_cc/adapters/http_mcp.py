"""Сторонні сервери MCP агентів: /api/v1/mcp (AH-165, для Codex — AH-346).

Верхній рівень відповіді — сервери Claude Code, як і було до Codex; сервери Codex — у полі `codex` тієї самої будови. Тіло запиту на
зміну називає агента: `agent` = claude (типово) або codex, а при додаванні ще й both."""
from __future__ import annotations
import asyncio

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

    def one(reg, refresh: bool) -> dict:
        try:
            return dict(reg.list(refresh), error="")
        except McpError as e:
            return {"available": True, "servers": [], "checked": None, "transports": list(reg.TRANSPORTS), "scopes": list(reg.SCOPES),
                    "cwd": reg.cwd, "error": str(e)}

    async def both(refresh=()) -> dict:
        r = regs()
        claude, codex = await asyncio.gather(*(run_in_threadpool(one, r[w], w in refresh) for w in ("claude", "codex")))
        return dict(claude, codex=codex)

    async def get(r):
        return _Json(await both(("claude", "codex") if r.query_params.get("refresh") == "1" else ()))

    def add(body: dict, whom: list[str], actor: str) -> None:
        done = []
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
        return _Json(await both(() if body.get("login") else whom))

    return [
        Route("/api/v1/mcp", v1(get, "agents-read"), methods=["GET"]),
        Route("/api/v1/mcp", v1(post, "agents"), methods=["POST"]),
        Route("/api/v1/mcp/{name:path}", v1(post, "agents"), methods=["POST"]),
    ]

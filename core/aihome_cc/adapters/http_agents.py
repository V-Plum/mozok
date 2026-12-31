"""Агенти: термінали, пам'ять, скіли, інструменти MCP, сторонні сервери MCP і під'єднання з мережі."""
from __future__ import annotations
import asyncio
import json

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route, WebSocketRoute

from .. import agent_log, agent_memory, agent_roles
from ..actions import ORIGIN
from ..agent_gateway import ASKED_IN
from ..facade import ServiceFacade
from .http_base import ORIGINS, _Json


class _FromChat:
    """Шлюз для розмови Mozok: той самий, але знає, з якої розмови виклик (журнал і підсумок дій, AH-238), а виклики
    доручення позначає як «без власника поруч» (AH-244)."""
    ASKED = ASKED_IN                       # спільний зі схваленням із Telegram (AH-170)

    def __init__(self, gateway, chat: str, errand: bool = False, role: str = ""):
        self._g, self._chat, self._errand, self.role = gateway, chat, errand, role      # role читає mcp_http.handle для списку інструментів

    def __getattr__(self, name):
        return getattr(self._g, name)

    def call(self, tool, args, actor):
        token = ORIGIN.set({"chat": self._chat})
        try:
            out = self._g.call(tool, args, actor, **({"errand": True} if self._errand else {}), **({"role": self.role} if self.role else {}))
        finally:
            ORIGIN.reset(token)
        if isinstance(out, dict) and out.get("status") == "approval_required" and out.get("approval_id"):
            self.ASKED.setdefault(out["approval_id"], self._chat)
            while len(self.ASKED) > 200:
                self.ASKED.pop(next(iter(self.ASKED)))
        return out

def routes(facade: ServiceFacade, g) -> list:
    authed, lan, owner_ok_ws, session_of, v1, web = g.authed, g.lan, g.owner_ok_ws, g.session_of, g.v1, g.web

    # ---- агенти (лише вікно застосунку: термінал = повний доступ до комп'ютера) ----
    async def agents_get(_r):
        return _Json(await run_in_threadpool(facade.agents.describe))

    async def agents_open(r):
        from ..agents import AgentError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        try:
            sess = await run_in_threadpool(
                facade.agents.open, str(body.get("provider") or ""), str(body.get("title") or ""),
                str(body.get("cwd") or ""), str(body.get("command") or ""),
                str(body.get("model") or ""), str(body.get("effort") or ""), str(body.get("mode") or ""))
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=400)
        facade.journal.add(r.state.actor, "agents.open", True, f"Відкрито сесію «{sess['title']}»")
        return _Json(dict(await run_in_threadpool(facade.agents.describe), opened=sess["id"]))

    async def agent_post(r):
        from ..agents import AgentError, JARVIS_ID
        from ..extensions import ext
        try:
            body = await r.json()
        except ValueError:
            body = {}
        sid = r.path_params["session_id"]
        ag = facade.agents
        try:
            if sid == JARVIS_ID:
                if isinstance(body.get("paused"), bool):
                    await run_in_threadpool(ag.set_jarvis_paused, body["paused"])
                    facade.journal.add(r.state.actor, "agents.jarvis", True,
                                       f"{ag.helper_name() or 'Помічника'} зупинено (стоп-кран)" if body["paused"] else f"{ag.helper_name() or 'Помічника'} увімкнено")
                elif body.get("restart"):
                    await run_in_threadpool(ag.stop_jarvis)
                    await asyncio.sleep(1.5)
                    facade.journal.add(r.state.actor, "agents.jarvis", True, f"{ag.helper_name() or 'Помічника'} перезапущено")
                else:
                    return _Json({"error": "paused або restart"}, status_code=400)
                facade.run_engine_now(ext.helper.engine if ext.helper else "assistant")
                await asyncio.sleep(2.5)
            elif body.get("close"):
                title = await run_in_threadpool(ag.close, sid)
                facade.journal.add(r.state.actor, "agents.close", True, f"Закрито сесію «{title}»")
            elif isinstance(body.get("set"), dict):
                o = body["set"]
                done = await run_in_threadpool(ag.set_options, sid, o.get("model"), o.get("effort"), o.get("mode"))
                if done:
                    facade.journal.add(r.state.actor, "agents.options", True,
                                       f"Параметри сесії «{ag._tab(sid)['title']}»: " + ", ".join(
                                           f"{k.split(':')[0]}={ag._tab(sid).get(k.split(':')[0])}" for k in done))
                return _Json(dict(await run_in_threadpool(ag.describe), changed=done))
            elif body.get("reopen"):
                sess = await run_in_threadpool(ag.reopen, sid)
                facade.journal.add(r.state.actor, "agents.open", True, f"Відкрито знову сесію «{sess['title']}»")
            else:
                return _Json({"error": "close, reopen, set, restart або paused"}, status_code=400)
        except KeyError:
            return _Json({"error": "unknown session"}, status_code=404)
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(await run_in_threadpool(ag.describe))

    async def agent_io(ws):
        """Термінал сесії для браузера: міст між сторінкою й хостом терміналів.

        Вікно застосунку ходить до хоста напряму; пристрій із мережі хоста не бачить (той слухає
        лише 127.0.0.1) — його канал іде через ядро, під сеансом пристрою з правом на дії.
        Рішення власника 25.12.2026: під'єднаний кодом пристрій має повний контроль.
        """
        import websockets
        if lan:
            sess = session_of(ws)
            if sess is None or not sess["agents"]:      # термінал — командний рядок комп'ютера: лише повний рівень (AH-257)
                await ws.close(code=4401 if sess is None else 4403)
                return
        elif not authed(ws) or not owner_ok_ws(ws) or (ws.headers.get("origin") and ws.headers["origin"] not in ORIGINS):
            await ws.close(code=4401)
            return
        ag = facade.agents
        sid = ws.path_params["session_id"]
        if not sid.replace("_", "").isalnum():
            await ws.close(code=4404)
            return
        up, sign = None, ""
        for fresh in (False, True):      # друга спроба — зі свіжою міткою запуску хоста (він міг перезапуститись)
            try:
                sign = await run_in_threadpool(ag.sign_host, "GET", f"/sessions/{sid}/io", b"", fresh)
                up = await websockets.connect(
                    f"ws://127.0.0.1:{ag.port}/sessions/{sid}/io?token={ag._token()}" + (f"&sign={sign}" if sign else ""),
                    max_size=None, open_timeout=5)
                break
            except Exception:      # noqa: BLE001 — хоста немає, сесії немає або підпис застарів
                if not sign:
                    break
        if up is None:
            await ws.close(code=4404)
            return
        await ws.accept()
        if lan:
            facade.journal.add("web:" + sess["name"], "agents.terminal", True, f"Термінал сесії {sid} відкрито з мережі")

        async def down():
            async for msg in up:
                await ws.send_text(msg if isinstance(msg, str) else msg.decode("utf-8", "replace"))

        async def upward():
            while True:
                await up.send(await ws.receive_text())

        async def guard():
            while True:      # сеанс відкликано, рівень знижено або доступ вимкнено — канал закрити
                await asyncio.sleep(3)
                s = session_of(ws)
                if s is None or not s["agents"]:
                    return
        tasks = [asyncio.create_task(down()), asyncio.create_task(upward())] + ([asyncio.create_task(guard())] if lan else [])
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await up.close()
            try:
                await ws.close()
            except RuntimeError:
                pass

    # ---- пам'ять агента (AH-231) ----
    def _memory_cwds() -> list[str]:
        from ..agent_place.place import separate
        from ..agents import DEFAULT_CWD
        if separate():                                           # пам'ять агентів — у теці їхнього користувача (AH-321, AH-329)
            return []
        out = [DEFAULT_CWD] + [c.meta.get("cwd") or "" for c in list(facade.chats.chats.values())] if facade.chats else [DEFAULT_CWD]
        try:
            out += [e.get("cwd") or "" for e in facade.errands.describe()["items"]] if getattr(facade, "errands", None) is not None else []
            out += [t.get("cwd") or "" for t in list(getattr(facade.agents, "_tabs", []))] if getattr(facade, "agents", None) is not None else []
        except Exception:                                        # noqa: BLE001 — доручення чи вкладки не читаються: пам'ять решти тек показуємо
            pass
        return out
    memory = agent_memory.AgentMemory(_memory_cwds)

    # Самі записи — JSONResponse, а не _Json: слова агента не перекладаються.
    async def agents_log(_r):
        """Підсумок дій агентів за день і тиждень (AH-238)."""
        def build():
            asked = facade.gateway.approvals.recent(100) if getattr(facade, "gateway", None) else []
            rows = facade.journal.tail(6000)[::-1]      # спершу рядки: саме це читання журнал і скорочує
            return agent_log.build(rows, list(facade.chats.chats.values()) if facade.chats else [], requests=asked, journal_since=facade.journal.since())
        return _Json(await run_in_threadpool(build))

    async def memory_get(r):
        try:
            if r.query_params.get("file"):
                return JSONResponse(await run_in_threadpool(memory.read, r.query_params.get("place") or "", r.query_params["file"]))
            return JSONResponse(await run_in_threadpool(memory.describe, r.query_params.get("place")))
        except agent_memory.MemoryError_ as e:
            return _Json({"error": str(e)}, status_code=404)

    async def memory_post(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        place, name, sha, who = str(body.get("place") or ""), str(body.get("file") or ""), str(body.get("sha") or ""), r.state.actor
        text = lambda k: body[k] if isinstance(body.get(k), str) else None
        try:
            if isinstance(body.get("body"), str):
                out = await run_in_threadpool(memory.save, place, name, sha, body["body"], text("description"), text("title"), text("hook"))
                facade.journal.add(who, "memory.edit", True, f"Пам'ять агента: виправлено запис «{out['title']}»")
                return JSONResponse(dict(await run_in_threadpool(memory.describe, place), saved=out))
            if body.get("delete") is True:
                title = (await run_in_threadpool(memory.read, place, name))["title"]
                gone = await run_in_threadpool(memory.delete, place, name, sha)
                facade.journal.add(who, "memory.delete", True, f"Пам'ять агента: видалено запис «{title}»")
                return JSONResponse(dict(await run_in_threadpool(memory.describe, place), deleted=gone["id"]))
            if isinstance(body.get("restore"), str):
                back = await run_in_threadpool(memory.restore, body["restore"])
                facade.journal.add(who, "memory.restore", True, f"Пам'ять агента: повернуто запис {back['file']}")
                return JSONResponse(await run_in_threadpool(memory.describe, back["place"]))
        except agent_memory.Changed as e:
            return _Json({"error": str(e), "changed": True}, status_code=409)
        except agent_memory.MemoryError_ as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json({"error": "Невідома дія."}, status_code=400)

    async def skills_get(_r):
        return _Json(await run_in_threadpool(facade.kit.describe))

    async def skills_set(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
            return _Json({"error": "enabled: true або false"}, status_code=400)
        out = await run_in_threadpool(facade.kit.set_enabled, body["enabled"])
        facade.journal.add(r.state.actor, "agents.skills", True, "Скіли для агентів " + ("увімкнено" if body["enabled"] else "вимкнено"))
        return _Json(out)

    # ---- під'єднання агентів з мережі: видати й відкликати (лише вікно застосунку) ----
    def links_info() -> dict:
        w = web.describe()
        bases = [*w["urls"], w["named_url"]]
        if web.plain_ok:      # Claude Code приймає https із нашим сертифікатом лише зі змінною NODE_EXTRA_CA_CERTS; де HTTP дозволено, лишаємо його
            bases = ["http://" + u.split("://", 1)[1] for u in bases]
        return {"links": facade.links.list(), "enabled": w["enabled"],
                "urls": [u + "/mcp" for u in bases], "tls": not web.plain_ok}

    async def links_get(_r):
        return _Json(await run_in_threadpool(links_info))

    async def links_post(r):
        from ..agent_gateway import GatewayError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        lid = r.path_params.get("link_id")
        try:
            if lid:
                if body.get("revoke") is not True:
                    return _Json({"error": "revoke: true"}, status_code=400)
                rec = await run_in_threadpool(facade.links.revoke, lid)
                facade.journal.add(r.state.actor, "mcp.link", True, f"Відкликано під'єднання агента «{rec['name']}»")
                return _Json(await run_in_threadpool(links_info))
            rec, tok = await run_in_threadpool(facade.links.create, body.get("name"))
        except KeyError:
            return _Json({"error": "unknown link"}, status_code=404)
        except GatewayError as e:
            return _Json({"error": str(e)}, status_code=400)
        facade.journal.add(r.state.actor, "mcp.link", True, f"Видано під'єднання агента «{rec['name']}»")
        # Токен віддається один раз — у цій відповіді; у журнал і лог не йде.
        return _Json(dict(await run_in_threadpool(links_info), created=rec, token=tok))

    # ---- сторонні сервери MCP ----
    async def mcp_get(r):
        from ..mcp_servers import McpError
        try:
            return _Json(await run_in_threadpool(facade.mcp.list, r.query_params.get("refresh") == "1"))
        except McpError as e:
            return _Json({"error": str(e)}, status_code=502)

    async def mcp_post(r):
        from ..mcp_servers import McpError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        name = r.path_params.get("name")
        mcp = facade.mcp
        try:
            if name is None:
                done = await run_in_threadpool(mcp.add, body)
                facade.journal.add(r.state.actor, "mcp.add", True, f"Додано сервер MCP «{done['name']}»")
            elif body.get("remove"):
                await run_in_threadpool(mcp.remove, name)
                facade.journal.add(r.state.actor, "mcp.remove", True, f"Вилучено сервер MCP «{name}»")
            elif body.get("login"):
                await run_in_threadpool(mcp.login, name)
                facade.journal.add(r.state.actor, "mcp.login", True, f"Вхід на сервер MCP «{name}»")
            elif body.get("logout"):
                await run_in_threadpool(mcp.logout, name)
                facade.journal.add(r.state.actor, "mcp.logout", True, f"Вихід із сервера MCP «{name}»")
            elif isinstance(body.get("update"), dict):
                done = await run_in_threadpool(mcp.update, name, body["update"])
                if done["changed"]:
                    facade.journal.add(r.state.actor, "mcp.update", True, f"Змінено сервер MCP «{name}»")
            else:
                return _Json({"error": "remove, login, logout або update"}, status_code=400)
            return _Json(await run_in_threadpool(mcp.list, not body.get("login")))
        except McpError as e:
            return _Json({"error": str(e)}, status_code=400)

    return [
        Route("/api/v1/memory", v1(memory_get, "agents-read"), methods=["GET"]),
        Route("/api/v1/memory", v1(memory_post, "agents"), methods=["POST"]),
        Route("/api/v1/agents", v1(agents_get, "agents-read"), methods=["GET"]),
        Route("/api/v1/agents/log", v1(agents_log, "agents-read"), methods=["GET"]),
        Route("/api/v1/agents", v1(agents_open, "agents"), methods=["POST"]),
        Route("/api/v1/agents/{session_id}", v1(agent_post, "agents"), methods=["POST"]),
        WebSocketRoute("/api/v1/agents/{session_id}/io", agent_io),
        Route("/api/v1/mcp", v1(mcp_get, "agents-read"), methods=["GET"]),
        Route("/api/v1/mcp", v1(mcp_post, "agents"), methods=["POST"]),
        Route("/api/v1/mcp/{name:path}", v1(mcp_post, "agents"), methods=["POST"]),
        Route("/api/v1/skills", v1(skills_get), methods=["GET"]),
        Route("/api/v1/skills", v1(skills_set, "local"), methods=["POST"]),
        Route("/api/v1/agent-links", v1(links_get, "local"), methods=["GET"]),
        Route("/api/v1/agent-links", v1(links_post, "local"), methods=["POST"]),
        Route("/api/v1/agent-links/{link_id}", v1(links_post, "local"), methods=["POST"]),
    ]


def tool_routes(facade: ServiceFacade, g) -> list:
    agent_authed = g.agent_authed

    async def agent_tools(r):
        if not agent_authed(r):
            return _Json({"error": "unauthorized"}, status_code=401)
        return _Json({"tools": facade.gateway.tools()})

    async def agent_call(r):
        from ..agent_gateway import GatewayError
        if not agent_authed(r):
            return _Json({"error": "unauthorized"}, status_code=401)
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        client = "".join(ch for ch in str(body.get("client") or "агент") if ch.isprintable())[:40].strip() or "агент"
        try:
            return _Json(await run_in_threadpool(facade.gateway.call, str(body.get("tool") or ""),
                                                 body.get("args"), "mcp:" + client))
        except GatewayError as e:
            return _Json({"status": "error", "error": str(e)})

    async def agent_mcp(r):
        """Протокол MCP для агентів, яких запускає Mozok (mcp_bridge.py): той самий обробник, що й для агентів із мережі."""
        import urllib.parse
        from .. import mcp_http as mcp_mod
        if not agent_authed(r):
            return _Json({"error": "unauthorized"}, status_code=401)
        try:
            msg = await r.json()
        except ValueError:
            return _Json({"error": "bad json"}, status_code=400)
        name = urllib.parse.unquote(r.headers.get("x-mozok-client", ""))
        client = "".join(ch for ch in name if ch.isprintable())[:40].strip() or "агент"
        gateway = facade.gateway
        cid, key = r.headers.get("x-mozok-chat", ""), r.headers.get("x-mozok-chat-key", "")
        chats = getattr(facade, "chats", None)
        chat = chats.by_key(cid, key) if chats is not None and cid and key else None
        if (cid or key) and chat is None:    # назвалась розмовою, але ключ не її (ядро перезапускалось, процес лишився): не вгадуємо, чи це доручення
            return _Json({"error": "unknown chat"}, status_code=401)
        if chat is not None:
            errand = chat.is_errand()        # доручення: сталі дозволи — лише позначені для доручень (AH-244)
            gateway, client = _FromChat(facade.gateway, cid, errand, agent_roles.role_of(chat.meta)), "Доручення" if errand else client
        out = await run_in_threadpool(mcp_mod.handle, gateway, msg, "mcp:" + client)
        return _Json(out) if out is not None else Response(status_code=202)

    return [
        Route("/api/agent/tools", agent_tools),
        Route("/api/agent/call", agent_call, methods=["POST"]),
        Route("/api/agent/mcp", agent_mcp, methods=["POST"]),
    ]


def mcp_routes(facade: ServiceFacade, g) -> list:
    # ---- MCP по HTTP для агентів з інших комп'ютерів (лише мережевий порт; токен під'єднання) ----
    async def mcp_http(r):
        from .. import mcp_http as mh
        got = r.headers.get("authorization", "")
        link = await run_in_threadpool(facade.links.check, got[7:].strip() if got.lower().startswith("bearer ") else "",
                                       r.client.host if r.client else "")
        if link is None:
            return _Json({"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
        if r.method != "POST":                   # потоків і сеансів немає: лише запит → відповідь
            return PlainTextResponse("", status_code=405, headers={"Allow": "POST"})
        try:
            body = json.loads(await r.body())
        except ValueError:
            return _Json({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status_code=400)
        actor = "mcp:" + link["name"]
        if isinstance(body, list):
            if not body or len(body) > 20:
                return _Json({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, status_code=400)
            out = [x for x in [await run_in_threadpool(mh.handle, facade.gateway, m, actor) for m in body] if x is not None]
            return _Json(out) if out else PlainTextResponse("", status_code=202)
        out = await run_in_threadpool(mh.handle, facade.gateway, body, actor)
        return _Json(out) if out is not None else PlainTextResponse("", status_code=202)

    return [
        Route("/mcp", mcp_http, methods=["GET", "POST", "DELETE"]),
    ]

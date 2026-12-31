"""Mozok — MCP-сервер (stdio) для агент-рантаймів.

Виставляє фасад ядра як MCP-інструменти. STANDALONE: агент-рантайм (Claude Code /
OpenClaw / Hermes) спавнить цей процес; він проксі до HTTP-API ЖИВОГО ядра
(127.0.0.1:8787), тож саме ядро недоторкане (його HTTP-адаптер = джерело правди).
Це «універсальний адаптер до агентів»: усі три рантайми говорять MCP.

Транспорт: stdio (дефолт; спавн підпроцесу) або `--http` (streamable-http, для
gateway на кшталт OpenClaw). URL ядра — env `AIHOME_CORE_URL` (дефолт :8787).
Ядро відповідає лише з токеном агентів (`state/agent_token` у теці даних, AH-255); він читається перед кожним запитом.

Додати в Claude Code:
  claude mcp add mozok -- python <тека ядра>\\mcp_server.py   (робить сам Mozok: «Налаштування» → «Під'єднання»)
"""
from __future__ import annotations
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from aihome_cc import paths  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402

CORE = os.environ.get("AIHOME_CORE_URL", "http://127.0.0.1:8787")
_TOKEN_FILE = str(paths.STATE / "agent_token")
mcp = MCPServer("aihome-control-center")


class _NoToken(Exception):
    """Токена агентів немає або він зіпсований; текст — готове пояснення для агента, без вмісту файла."""


def _token() -> str:
    """Токен агентів читається щоразу: ядро могло його змінити, поки сесія працює.
    Вміст файла ніколи не потрапляє в текст помилки: її читає агент, і вона лишається в його розмові."""
    try:
        with open(_TOKEN_FILE, "rb") as f:
            raw = f.read(4096)
    except OSError:
        raise _NoToken(f"немає токена агентів ({_TOKEN_FILE}): запустіть Mozok або перевірте змінну MOZOK_DATA") from None
    tok = raw.decode("ascii", "replace").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{32,}", tok):
        raise _NoToken(f"файл токена агентів пошкоджено ({_TOKEN_FILE}): перезапустіть Mozok, він створить новий")
    return tok


def _why(e: Exception) -> str:
    """Причина невдалого запиту до ядра простими словами."""
    if isinstance(e, _NoToken):
        return str(e)
    if isinstance(e, urllib.error.HTTPError):
        if e.code == 401:
            return "ядро Mozok не прийняло токен агентів: перезапустіть цю сесію агента (або сам Mozok)"
        return f"ядро Mozok відповіло помилкою {e.code}"
    return f"ядро Mozok недоступне ({CORE}): {type(e).__name__}"


def _get(path: str) -> dict:
    # Стан дому й поведінку ядро віддає лише з токеном (AH-255).
    try:
        req = urllib.request.Request(f"{CORE}{path}", headers={"Authorization": "Bearer " + _token()})
        with urllib.request.urlopen(req, timeout=6) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"error": _why(e)}


@mcp.tool(description="Стан ядра Mozok: uptime, вік heartbeat, здоровʼя двигунів.")
def get_status() -> dict:
    return _get("/status")


@mcp.tool(description="Телеметрія двигунів ядра: watchdog (проблеми, HA-reachable), "
                     "collector (rate/events), наглядач помічника (alive/heartbeat-age), двигуни плагінів.")
def get_telemetry() -> dict:
    return _get("/telemetry")


@mcp.tool(description="Коротке зведення здоровʼя розумного будинку — для швидкої відповіді агента.")
def house_health() -> dict:
    s = _get("/status")
    t = _get("/telemetry")
    if "error" in s:
        return s
    wd = t.get("watchdog", {}) or {}
    who = s.get("helper") or {}                       # помічник під власним наглядачем дому
    helper = t.get(who.get("engine"), {}) or {}
    col = t.get("collector", {}) or {}
    return {
        "core_uptime_sec": s.get("uptime_sec"),
        "engines": {k: v.get("health") for k, v in (s.get("engines") or {}).items()},
        "ha_reachable": wd.get("ha_reachable"),
        "watchdog_problem_count": wd.get("problem_count"),
        "watchdog_problems": wd.get("problems"),
        **({"assistant": {"name": who.get("name"), "alive": helper.get("alive"),
                          "heartbeat_age_min": helper.get("heartbeat_age_min")}} if who else {}),
        "collector_events_per_sec": col.get("in_per_sec"),
    }


@mcp.tool(description="Аналітика стору поведінки (Behavior Analytics): згруповані лічильники подій "
                     "за ОДНИМ виміром. dimension: role|zone|entity|domain|reason|floor|src|hour "
                     "(hour — година UTC). hours — вікно в годинах (0/none = весь стор). "
                     "Опц. фільтри zone/role. Приклад: dimension='entity', hours=24 → топ-сутності за добу.")
def query_behavior(dimension: str = "role", hours: int = 24, top: int = 15,
                   zone: str = "", role: str = "") -> dict:
    params = {"dimension": dimension, "hours": hours, "top": top}
    if zone:
        params["zone"] = zone
    if role:
        params["role"] = role
    return _get("/behavior?" + urllib.parse.urlencode(params))


@mcp.tool(description="Багатовимірне зведення стору поведінки за N годин: за роллю, топ-сутності, "
                     "за зоною, за reason (deadband/heartbeat/change). Одним викликом — повна картина.")
def behavior_summary(hours: int = 24, top: int = 10) -> dict:
    return _get(f"/behavior/summary?" + urllib.parse.urlencode({"hours": hours, "top": top}))


@mcp.tool(description="Behavior Фаза C — КУРОВАНИЙ звіт кандидатів причинності. Шукає спрямовані "
                     "пари подій A→B, що йдуть разом частіше за випадковість, і подає їх з lift "
                     "(у скільки разів B частіше слідує за A), медіанним лагом і підтримкою. Розділяє: "
                     "actionable (поведінкові патерни БЕЗ наявної автоматизації — кандидати на пропозицію), "
                     "already_automated (валідація), sensor_artifacts (redundant-канали одного пристрою). "
                     "Це ГІПОТЕЗИ, не факти. Дефолт: 14 днів, вікно 180с. Для інтерпретації в пропозиції власнику.")
def behavior_patterns(hours: int = 336, window_sec: int = 180,
                      min_support: int = 8, min_lift: float = 4.0, top: int = 40) -> dict:
    return _get("/patterns/report?" + urllib.parse.urlencode({
        "hours": hours, "window_sec": window_sec, "min_support": min_support,
        "min_lift": min_lift, "top": top}))


@mcp.tool(description="Зведення присутності зі сховища поведінки дому, якщо дім його веде: години вдома й поза домом, "
                     "виїзди й повернення, покриття трекінгом. days — останні N діб, або since='YYYY-MM-DD'.")
def people_stats(days: float = 7, since: str = "") -> dict:
    try:
        import importlib
        bdir = str(paths.house("behavior"))
        if bdir not in sys.path:
            sys.path.insert(0, bdir)
        import people_stats as P
        P = importlib.reload(P)          # правки звіту — без рестарту MCP-сервера
        return P.stats(days=None if since else days, since=since or None)
    except Exception as e:
        return {"error": f"people_stats: {e!r}"}


# ---- інструменти mozok_* (AH-164, AH-184): каталог один — у ядрі (agent_gateway.TOOLS), тут лише обгортки ----
# Рівні ризику ті самі, що в застосунку: safe виконується одразу; confirm створює запит, який власник
# дозволяє або відхиляє в Mozok; dangerous агентам недоступне. Схвалити запит звідси неможливо.
_AGENT = os.environ.get("MOZOK_AGENT") or os.environ.get("CLAUDE_CODE_ENTRYPOINT") or "агент"


def _call(tool: str, args: dict) -> dict:
    try:
        token = _token()
        req = urllib.request.Request(
            f"{CORE}/api/agent/call", method="POST",
            data=json.dumps({"tool": tool, "args": args, "client": _AGENT}).encode("utf-8"),
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"status": "error", "error": _why(e)}


def _wait(id: str, timeout_sec: int | None = None) -> dict:
    import time
    end = time.time() + max(1, min(int(timeout_sec or 90), 110))
    while True:
        r = _call("approval_status", {"id": id})
        if r.get("status") != "ok" or (r.get("result") or {}).get("status") != "pending" or time.time() >= end:
            return r
        time.sleep(2)


def _register() -> None:
    import inspect
    from typing import Any
    from aihome_cc.mcp_http import tool_list
    kinds = {"string": str, "integer": int, "number": float, "boolean": bool, "object": dict, "null": None}
    for t in tool_list():
        name = t["name"][len("mozok_"):]
        if name == "approval_wait":
            mcp.tool(name=t["name"], description=t["description"])(_wait)
            continue

        def run(_tool=name, **args) -> dict:
            return _call(_tool, {k: v for k, v in args.items() if v is not None or _tool in ("notifications_mute", "adapt_set")})
        schema, sig, notes = t["inputSchema"], [], {"return": dict}
        for p, spec in sorted(schema["properties"].items(), key=lambda x: x[0] not in schema["required"]):
            kind = Any if not spec else kinds[spec["type"]] if "type" in spec else kinds[spec["anyOf"][0]["type"]] | None
            need = p in schema["required"]
            notes[p] = kind if need or kind is Any else kind | None
            sig.append(inspect.Parameter(p, inspect.Parameter.KEYWORD_ONLY, default=inspect.Parameter.empty if need else None, annotation=notes[p]))
        run.__name__, run.__signature__, run.__annotations__ = t["name"], inspect.Signature(sig, return_annotation=dict), notes
        mcp.tool(name=t["name"], description=t["description"])(run)


_register()


if __name__ == "__main__":
    mcp.run(transport="streamable-http" if "--http" in sys.argv else "stdio")

"""MCP по HTTP для агентів з інших комп'ютерів домашньої мережі (AH-169).

Точка `POST /mcp` на мережевому порту: JSON-RPC MCP (Streamable HTTP без потоків — кожен запит дістає
звичайну відповідь JSON). Інструменти ті самі `mozok_*`, що й у локального проксі, і йдуть у той самий
шлюз агентів: рівні ризику, запити на схвалення й сталі дозволи діють однаково.

Доступ — за токеном під'єднання (`Links`): застосунок видає його один раз, у файлі лежить лише відбиток
SHA-256; кожне під'єднання відкликається окремо. Назва під'єднання стає іменем агента в запитах і журналі.
"""
from __future__ import annotations
import hashlib
import hmac
import json
import pathlib
import secrets
import threading
import time

from . import agent_roles, eyes, paths
from . import __version__
from .agent_gateway import GatewayError, TOOLS

_LINKS = paths.STATE / "agent_links.json"
MAX_LINKS = 20
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
WAIT_MAX = 110


class Links:
    """Під'єднання агентів з мережі: назва + відбиток токена."""

    def __init__(self, path: pathlib.Path = _LINKS, now=time.time):
        self.path, self._now = path, now
        self._lock = threading.RLock()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            self._items: list[dict] = [r for r in raw if isinstance(r, dict) and r.get("id") and r.get("hash")]
        except (OSError, ValueError):
            self._items = []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._items, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _public(r: dict) -> dict:
        return {k: r.get(k) for k in ("id", "name", "created", "used", "ip")}

    def list(self) -> list[dict]:
        with self._lock:
            return [self._public(r) for r in self._items]

    def create(self, name: str) -> tuple[dict, str]:
        """Повертає (запис, токен). Токен більше ніде не зберігається й удруге не показується."""
        name = "".join(ch for ch in " ".join(str(name or "").split()) if ch.isprintable())[:40].strip()
        if not name:
            raise GatewayError("Дайте під'єднанню назву, наприклад «Claude Code на Office-PC».")
        with self._lock:
            if any(r["name"].lower() == name.lower() for r in self._items):
                raise GatewayError(f"Під'єднання «{name}» уже є. Відкличте його або дайте іншу назву.")
            if len(self._items) >= MAX_LINKS:
                raise GatewayError("Забагато під'єднань. Відкличте зайві.")
            token = "mzk_" + secrets.token_urlsafe(32)
            rec = {"id": "al_" + secrets.token_hex(5), "name": name, "created": self._now(), "used": None, "ip": None,
                   "hash": hashlib.sha256(token.encode()).hexdigest()}
            self._items.append(rec)
            self._save()
            return self._public(rec), token

    def check(self, token: str, ip: str = "") -> dict | None:
        if not token:
            return None
        h = hashlib.sha256(token.encode()).hexdigest()
        with self._lock:
            hit = None
            for r in self._items:               # без раннього виходу: час не залежить від місця запису
                if hmac.compare_digest(r["hash"], h):
                    hit = r
            if hit is None:
                return None
            now = self._now()
            if hit["used"] is None or now - hit["used"] > 60 or hit["ip"] != ip:
                hit.update(used=now, ip=ip)
                self._save()
            return self._public(hit)

    def revoke(self, lid: str) -> dict:
        with self._lock:
            for r in self._items:
                if r["id"] == lid:
                    self._items.remove(r)
                    self._save()
                    return self._public(r)
        raise KeyError(lid)


# ---- каталог інструментів у вигляді MCP ----
_TYPES = {"string": {"type": "string"}, "integer": {"type": "integer"}, "number": {"type": "number"},
          "boolean": {"type": "boolean"}, "object": {"type": "object"}, "null": {"type": "null"}, "any": {}}


def _schema(params: dict) -> dict:
    props, required = {}, []
    for name, spec in params.items():
        optional = spec.endswith("?")
        kinds = [_TYPES[k] for k in spec.rstrip("?").split("|")]
        props[name] = kinds[0] if len(kinds) == 1 else {"anyOf": kinds}
        if not optional:
            required.append(name)
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


_HINT = (" Якщо відповідь має status=approval_required — власник має дозволити це в Mozok; далі "
         "mozok_approval_wait з approval_id. Не повторюйте запит і не шукайте обхідних шляхів.")


def tool_list(role: str = "") -> list[dict]:
    """role — роль розмови (AH-235): чого вона не має, того агент і не бачить."""
    out = []
    for name, t in TOOLS.items():
        if agent_roles.tool_refusal(role, name, bool(t.get("read"))):
            continue
        out.append({"name": "mozok_" + name, "description": "Mozok: " + t["description"] + ("" if t.get("read") or role in ("voice", "assistant") else _HINT),
                    "inputSchema": _schema(t["params"]),
                    "annotations": {"readOnlyHint": bool(t.get("read"))}})
    if role in ("watcher", "voice", "assistant") or not agent_roles.known(role):      # запитів не створює або (голос, помічник у Telegram) на рішення не чекає: людина слухає
        return out
    out.append({"name": "mozok_approval_wait",
                "description": "Mozok: дочекатися рішення власника щодо запиту (до timeout_sec, не більше 110 с). "
                               "Повертає стан; якщо досі pending — можна викликати ще раз. unknown — ядро перезапустилось під час дії: невідомо, чи вона виконалась; прочитайте стан, не повторюйте наосліп.",
                "inputSchema": _schema({"id": "string", "timeout_sec": "integer?"}),
                "annotations": {"readOnlyHint": True}})
    return out


INSTRUCTIONS = ("Mozok — керування розумним домом і цим комп'ютером. Читання виконується одразу. Дії з підтвердженням "
                "стають запитом, який власник дозволяє або відхиляє у вікні Mozok; небезпечні дії агентам недоступні. "
                "Дім і Home Assistant — інструменти mozok_ha_*. Як робити це добре — mozok_guide: до першої дії прочитайте тему safety і тему завдання.")


def _err(mid, code: int, text: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}


def _call_tool(gateway, name: str, args, actor: str, sleep=time.sleep) -> dict:
    if not isinstance(name, str) or not name.startswith("mozok_"):
        raise GatewayError(f"Інструмента «{name}» немає.")
    tool = name[len("mozok_"):]
    if tool == "approval_wait":
        args = dict(args or {})
        timeout = args.pop("timeout_sec", 90)
        if isinstance(timeout, bool) or not isinstance(timeout, int):
            raise GatewayError("Параметр «timeout_sec»: ціле число.")
        end = time.time() + max(1, min(timeout, WAIT_MAX))
        while True:
            r = gateway.call("approval_status", args, actor)
            if r["result"]["status"] != "pending" or time.time() >= end:
                return r
            sleep(2)
    return gateway.call(tool, args, actor)


def handle(gateway, msg, actor: str, sleep=time.sleep) -> dict | None:
    """Одне повідомлення JSON-RPC → відповідь, або None для сповіщення."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
    mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:
        return None                              # сповіщення (notifications/initialized тощо) — без відповіді
    if not isinstance(params, dict):
        return _err(mid, -32602, "Invalid params")
    if method == "initialize":
        want = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "mozok", "title": "Mozok", "version": __version__},
            "instructions": INSTRUCTIONS}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": tool_list(getattr(gateway, "role", ""))}}
    if method == "tools/call":
        try:
            out = _call_tool(gateway, params.get("name"), params.get("arguments"), actor, sleep)
        except GatewayError as e:
            out = {"status": "error", "error": str(e)}
        except Exception as e:                   # noqa: BLE001 — збій ядра не має рвати сеанс агента
            out = {"status": "error", "error": f"Внутрішня помилка Mozok: {e!r}"}
        seen = eyes.attach(str(params.get("name")), out, getattr(gateway, "_chat", ""), actor)      # AH-230
        if seen:                                 # без structuredContent: побачивши його, клієнти пропускають зображення
            return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}, *seen], "isError": False}}
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
            "structuredContent": out, "isError": out.get("status") == "error"}}
    return _err(mid, -32601, f"Method not found: {method}")

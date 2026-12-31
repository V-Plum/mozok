"""Термінали агентів, коли ті живуть окремо від ядра (AH-321).

Той самий хост терміналів (ptyhost.py) працює всередині служби агентів і слухає не порт, а сокет `host.sock`, куди пускає
лише користувача ядра: токена чи підпису туди не шлемо, бо по той бік — агенти. Служба живе окремо, тож перезапуск ядра
термінали переживають.

Усе, що звідти приходить, написав користувач агентів: ядро бере лише знайомі поля знайомих видів.
"""
from __future__ import annotations
import http.client
import json
import re
import socket
import threading
import time

from .. import ptyhost, safe_json
from ..agents import JARVIS_ID, AgentError, AgentRegistry
from .place import Recent

MAX_REPLY = 1_000_000
MAX_FRAME = 8_000_000                # хвіст виводу після під'єднання: 400 тисяч символів, кожен до шести байтів у JSON
FRESH = 1.0                          # с, доки віримо станам сесій
DOWN = 3.0                           # с після мовчання хоста, коли не питаємо знову
# Claude Code і bun встановлюються в домівку користувача агентів, а системний профіль оболонки про це не знає.
PROGRAMS = 'export PATH="$HOME/.local/bin:$HOME/.bun/bin:$PATH"; '
_ID = re.compile(r"[A-Za-z0-9_]{1,40}\Z")


# ---- лише знайоме ----
def _text(v, size: int = 80) -> str:
    return "".join(ch for ch in v[:size] if ch.isprintable()) if isinstance(v, str) else ""


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and -1e15 < v < 1e15 else None      # NaN теж ні


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def clean_session(raw) -> dict | None:
    s = _dict(raw)
    if not isinstance(s.get("id"), str) or not _ID.match(s["id"]):
        return None
    meta = _dict(s.get("meta"))
    return {"id": s["id"], "title": _text(s.get("title"), 60), "pid": _num(s.get("pid")), "alive": s.get("alive") is True, "started": _num(s.get("started")) or 0,
            "ended": _num(s.get("ended")), "exit_code": _num(s.get("exit_code")), "last_output": _num(s.get("last_output")), "cols": _num(s.get("cols")) or 0,
            "rows": _num(s.get("rows")) or 0, "clients": _num(s.get("clients")) or 0, "command": _text(s.get("command")),
            "meta": {"provider": _text(meta.get("provider")), "tab": meta.get("tab") is True, "session": _text(meta.get("session"))}}


def clean_state(raw) -> dict | None:
    """Стан сесії від збирача (agent_status.py): ті самі поля, що читає AgentRegistry._status."""
    if not isinstance(raw, dict):
        return None
    model, ctx, cost, att = (_dict(raw.get(k)) for k in ("model", "context", "cost", "attention"))
    subs, tasks = _dict(raw.get("subagents")), raw.get("tasks")
    return {"model": {"id": _text(model.get("id")), "name": _text(model.get("name"))} if model else None, "effort": _text(raw.get("effort")) or None,
            "mode": _text(raw.get("mode")) or None, "fast": raw.get("fast") is True, "context": {k: _num(ctx.get(k)) for k in ("pct", "size", "tokens")} if ctx else None,
            "cost": {k: _num(cost.get(k)) for k in ("usd", "api_ms", "added", "removed")} if cost else None, "version": _text(raw.get("version")) or None,
            "working": raw.get("working") is True, "since": _num(raw.get("since")), "turns": _num(raw.get("turns")) or 0,
            "attention": {"text": _text(att.get("text"), 200), "type": _text(att.get("type")), "at": _num(att.get("at"))} if att else None,
            "subagents": {_text(k): {"type": _text(_dict(v).get("type")), "started": _num(_dict(v).get("started"))} for k, v in list(subs.items())[:50]},
            "tasks": [{}] * min(len(tasks), 200) if isinstance(tasks, list) else [], "updated": _num(raw.get("updated"))}


def clean_limits(raw) -> dict | None:
    rows = {_text(k): {"used": _num(v.get("used")), "resets_at": _num(v.get("resets_at"))}
            for k, v in list(_dict(_dict(raw).get("limits")).items())[:10] if isinstance(v, dict) and _num(v.get("used")) is not None}
    return {"limits": rows, "updated": _num(raw.get("updated"))} if rows else None


SILENT = "Хост терміналів не відповідає."


class _Unix(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)

    def cut(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):            # ще не під'єднався (там своя межа) або вже закрито
            pass


class PlaceRegistry(AgentRegistry):
    """Реєстр терміналів, чий хост — у службі агентів."""
    NO_HOST = "Служба агентів не відповідає. Подробиці — journalctl -u mozok-agent."

    def __init__(self, log, place, tabs_path=None, make_ready=lambda: None):
        super().__init__(log, spawn_host=False, **({"tabs_path": tabs_path} if tabs_path else {}))
        self.place, self.port, self.url = place, None, "mozok-agent"
        self.make_ready = make_ready                 # токен і скіли на боці агентів — перед запуском
        self._states = Recent(self._look, FRESH, log)
        self._down_until = -1e9
        self._odd_version = False

    # ---- хост ----
    def sign_host(self, method: str, target: str, body: bytes = b"", fresh: bool = False) -> str:
        return ""                                    # сокет пускає лише ядро; підпис власника агентам не показуємо

    def _call(self, path: str, body: dict | None = None, timeout: float = 6.0, _again: bool = False):
        if time.monotonic() < self._down_until:
            raise AgentError(SILENT)
        conn = _Unix(self.place.host_socket, timeout)
        stopper = threading.Timer(timeout, conn.cut)      # межа на всю відповідь, а не на кожен її байт
        stopper.daemon = True
        stopper.start()
        try:
            conn.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body).encode("utf-8"), {"Content-Type": "application/json"})
            r = conn.getresponse()
            raw = r.read(MAX_REPLY + 1)
            got = safe_json.loads(raw) if len(raw) <= MAX_REPLY else None
            if not isinstance(got, dict):
                raise ValueError("не об'єкт")
        except Exception as e:                       # noqa: BLE001 — що б звідти не прийшло, для нас це мовчання
            self._down_until = time.monotonic() + DOWN
            raise AgentError(SILENT) from e
        finally:
            stopper.cancel()
            conn.close()
        if r.status != 200:
            raise AgentError(_text(got.get("error"), 300) or str(r.status))
        if path == "/info":
            return {"version": _num(got.get("version")), "pid": _num(got.get("pid")), "started": _num(got.get("started")) or 0}
        if path == "/sessions" and body is None:
            rows = got.get("sessions")
            return {"sessions": [s for s in map(clean_session, rows[:100] if isinstance(rows, list) else []) if s and s["id"] != JARVIS_ID]}
        if path == "/sessions":
            made = clean_session(got)
            if made is None or made["id"] != body["id"]:
                raise AgentError(SILENT)
            return made
        return {}

    def host_info(self) -> dict | None:
        info = super().host_info()
        if info and info["version"] != ptyhost.VERSION:
            if not self._odd_version:
                self._odd_version = True
                self.log.warning("агенти: служба агентів іншої версії, ніж ядро, — перезапустіть mozok-agent")
            return None
        return info

    async def io(self, sid: str):
        import websockets
        return await websockets.unix_connect(self.place.host_socket, f"ws://localhost/sessions/{sid}/io", max_size=MAX_FRAME, open_timeout=5)

    # ---- що запускати ----
    def providers(self) -> list[dict]:
        return [dict(p, title="Термінал") if p["id"] == "shell" else p for p in super().providers()]

    def _programs(self) -> tuple[str | None, str | None]:
        return self.place.claude(), self.place.codex()

    def open(self, *a, **kw) -> dict:
        try:
            self.place.look()                        # щойно встановлений Claude Code вже можна запускати
        except OSError as e:
            raise AgentError(str(e)) from e
        return super().open(*a, **kw)

    def _is_folder(self, path: str) -> bool:
        return self.place.folder(path)

    def _argv(self, tab: dict, restore: bool) -> list[str]:
        if tab["provider"] == "shell":
            return ["/bin/bash", "-lc", PROGRAMS + "exec /bin/bash -i"]      # у користувача агентів оболонки для входу немає
        if tab["provider"] == "custom":
            if not (tab.get("command") or "").strip():
                raise AgentError("Вкажіть команду.")
            return ["/bin/bash", "-lc", PROGRAMS + tab["command"]]
        try:
            self.make_ready()
            if tab["provider"] == "codex":
                return ["codex"] + (self.kit.codex_args() if self.kit is not None else [])
            known = self.place.ask("terminal", tab=tab["id"], session=tab["session"]) is True      # відмова тут — запобіжник не працює: не запускаємо
            argv = ["claude", "--resume" if known else "--session-id", tab["session"], "--name", tab["title"], "--settings", self.place.terminal_file(tab["id"] + ".settings.json")]
            for flag, key in (("--model", "model"), ("--effort", "effort"), ("--permission-mode", "mode")):
                if tab.get(key):
                    argv += [flag, tab[key]]
            if self.kit is not None:
                argv += self.kit.claude_args()
                servers = self.kit.servers("Claude Code")
                if servers:
                    argv += ["--mcp-config", self.place.private_file(tab["id"] + ".mcp.json", json.dumps({"mcpServers": servers}, ensure_ascii=False))]
            return argv
        except OSError as e:                         # запобіжника чи токена на місці немає — не запускаємо
            raise AgentError(str(e)) from e

    def close(self, tid: str) -> str:
        """Служба мовчить — вкладку не забуваємо: інакше її процес працював би далі, а власник його вже не бачив би."""
        self._tab(tid)
        self._down_until = -1e9
        self._call("/info")
        return super().close(tid)

    # ---- стан сесій ----
    def set_options(self, tid: str, model=None, effort=None, mode=None) -> list[str]:
        """Чи сесія вільна, питаємо зараз: стан для сторінок міг застаріти, а працюючу перезапускати не можна."""
        try:
            self._states.now()
        except OSError as e:
            raise AgentError(str(e)) from e
        return super().set_options(tid, model, effort, mode)

    def _read_state(self, key: str) -> dict | None:
        return (self._states.get() or {}).get(key)

    def _look(self) -> dict:
        raw = _dict(self.place.ask("terminal_states", tabs=[t["id"] for t in list(self._tabs)]))
        return {k: clean_limits(v) if k == "_limits" else clean_state(v) for k, v in raw.items()}

    def _renew_state(self, tid: str) -> None:
        pass                                         # це робить прохання terminal перед запуском

    def _forget_state(self, tid: str) -> None:
        self.place.yes("terminal_drop", tab=tid)

    # ---- помічник ----
    def launch_jarvis(self, argv: list[str], env: dict, cwd: str, title: str) -> None:
        raise AgentError("Помічник у Telegram на Linux ще недоступний.")

    def jarvis_alive(self) -> bool:
        return False

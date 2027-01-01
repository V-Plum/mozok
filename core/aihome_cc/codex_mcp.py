"""Сторонні сервери MCP для Codex (AH-346): те саме, що mcp_servers.py для Claude Code, — перелік, стан, зміни, вхід.

Усе робить офіційний CLI. Читання, стан і запис — `codex app-server` (config/read, mcpServerStatus/list, config/batchWrite): визначення
їде через stdin, тож секрети не світяться в рядку запуску, як було б із `codex mcp add --env KEY=…`, а коментарі й решта config.toml
лишаються. Вхід і вихід — `codex mcp login / logout`.

Чим Codex відрізняється: сервери лише загальні для користувача (записані в `.codex/config.toml` проєкту показуємо, але не правимо),
старого типу SSE немає, а зміна — один запис: або пройшла вся, або ніяк, тож повертати старе не треба."""
from __future__ import annotations
import re
import subprocess

from .agents import DEFAULT_CWD
from .codex_cli import clean_env
from .codex_rpc import RpcError, Session
from .mcp_servers import _NAME, McpError, McpRegistry
from .os_process import NO_WINDOW

# Не про з'єднання, а про волю людини: лишається, навіть коли міняється тип сервера.
_KEEP = ("enabled", "startup_timeout_sec", "tool_timeout_sec", "enabled_tools", "disabled_tools")
_FIELDS = {"command": "command", "args": "args", "env": "env", "url": "url", "headers": "http_headers"}      # наша назва → як у config.toml
# Помилка Codex може дослівно процитувати значення з config.toml: назовні йдуть лише відомі причини.
_KNOWN = (("invalid transport", "неповне або суперечливе визначення сервера"), ("invalid configuration", "Codex не прийняв таких налаштувань; якщо їх не міняли, перевірте config.toml"),
          ("немає відповіді", "Codex не відповів вчасно"), ("процес завершився", "Codex завершив роботу, не відповівши"))


def _why(e: Exception) -> str:
    said = str(e).lower()
    return next((text for key, text in _KNOWN if key in said), "Codex відмовив")


def _ours(d: dict) -> dict:
    """Визначення з config.toml мовою mcp_servers.py."""
    if d.get("url"):
        h = d.get("http_headers")
        return {"type": "http", "url": str(d["url"]), **({"headers": dict(h)} if isinstance(h, dict) and h else {})}
    env = d.get("env")
    return {"type": "stdio", "command": str(d.get("command") or ""), "args": [str(a) for a in d.get("args") or []], **({"env": dict(env)} if isinstance(env, dict) and env else {})}


def _theirs(d: dict) -> dict:
    return {_FIELDS[k]: v for k, v in d.items() if k in _FIELDS}


def _state(row: dict, d: dict | None) -> tuple[str, str]:
    """(стан, слова) сервера з mcpServerStatus/list."""
    if d is not None and d.get("enabled") is False or row.get("runtimeStatus") == "disabled":
        return "off", "Disabled"
    if row.get("authStatus") == "notLoggedIn" or row.get("runtimeStatus") == "authenticationRequired":
        return "auth", "Needs authentication"
    if row.get("toolsError") or row.get("runtimeStatus") in ("failed", "cancelled"):
        return "fail", "Failed to connect"
    return "ok", "Connected"


class CodexMcp(McpRegistry):
    NAME = "Codex"
    TRANSPORTS = ("stdio", "http")
    SCOPES = ("user",)

    def __init__(self, log, cli, cwd: str = DEFAULT_CWD, runner=None, own_login: bool = True):
        """cli — codex_cli.CodexCli: де Codex і як його запустити. own_login=False — агенти під власним користувачем ОС (AH-326):
        сторінка входу не відкрилась би в браузері людини, а ключ ліг би не в той профіль."""
        super().__init__(log, cwd=cwd, runner=runner)
        self._codex, self.own_login = cli, own_login
        self._defs: dict[str, tuple[str, dict]] = {}      # визначення з останнього читання: {ім'я: (область, як у config.toml)}

    def exe(self) -> str | None:
        return self._codex.exe()

    def _ask(self, *calls, wait: float = 60.0) -> list:
        exe = self.exe()
        if not exe:
            raise McpError("Codex не знайдено на цьому комп'ютері.")
        try:
            with Session(self._codex._spawn, exe, wait) as s:
                return [s.call(m, p) for m, p in calls]
        except (RpcError, OSError) as e:
            raise McpError(_why(e)[:1].upper() + _why(e)[1:] + ".") from None      # без ланцюжка: у ньому текст Codex

    def _run_cli(self, args: list[str], stdin: str | None = None, timeout: float = 90) -> tuple[int, str, str]:
        exe = self.exe()
        if not exe:
            raise McpError("Codex не знайдено на цьому комп'ютері.")
        try:
            r = subprocess.run([exe, "mcp", *args], input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               cwd=self.cwd, timeout=timeout, env=clean_env(), creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired as e:
            raise McpError("Codex не відповів вчасно.") from e
        except OSError as e:
            raise McpError(f"Не вдалося запустити Codex: {e}") from e
        return r.returncode, r.stdout or "", r.stderr or ""

    # ---- читання ----
    _READ = ("config/read", {"cwd": None, "includeLayers": False})

    def _take(self, user, here) -> None:
        rows = lambda got: {str(n): d for n, d in (((got or {}).get("config") or {}).get("mcp_servers") or {}).items() if isinstance(d, dict)}      # noqa: E731
        mine, all_ = rows(user), rows(here)
        self._defs = {**{n: ("user", d) for n, d in mine.items()}, **{n: ("project", d) for n, d in all_.items() if n not in mine}}      # проєкт міг дописати щось до сервера людини: сервер однаково її

    def _reads(self) -> tuple:
        return self._READ, ("config/read", {"cwd": self.cwd, "includeLayers": False})

    def _fresh(self) -> None:
        """Перед зміною — те, що в config.toml зараз: його могли поправити поза Mozok."""
        self._take(*self._ask(*self._reads(), wait=30.0))

    def _definitions(self) -> dict[str, tuple[str, dict]]:
        return {n: (scope, _ours(d)) for n, (scope, d) in self._defs.items()}

    def _rows(self) -> list[dict]:
        with self._lock:
            self._fresh()
            defs = dict(self._defs)
        try:
            status, = self._ask(("mcpServerStatus/list", {"detail": "toolsAndAuthOnly"}), wait=75.0)      # сам Codex чекає сервер 30–60 с
        except McpError as e:      # сервер, що завис, не має ховати переліку: його ж треба змогти вилучити
            self.log.info("Codex: стану серверів MCP не отримано: %s", e)
            status, self._note = None, "Codex не сказав, у якому стані сервери. Можливо, один із них не відповідає."
        seen = {str(r.get("name")): r for r in (status or {}).get("data") or [] if isinstance(r, dict) and r.get("name")}
        out = []
        for name in {**defs, **seen}:
            r, (_scope, d) = seen.get(name), defs.get(name, (None, None))
            state, text = _state(r, d) if r is not None else ("off", "Disabled") if d and d.get("enabled") is False else ("unknown", "Not checked")
            http = bool(d.get("url")) if d else bool((r or {}).get("httpOrigin"))
            out.append({"name": name, "target": str((r or {}).get("httpOrigin") or ""), "transport": "http" if http else "stdio", "state": state, "status": text,
                        "plugin": name not in defs})
        return out

    # ---- зміни ----
    def _expand(self, command: str) -> str:
        if self.own_login:
            return super()._expand(command)
        if command.startswith("~") or "$" in command:      # агенти — інший користувач: змінні ядра не для них, а сам Codex їх не підставляє
            raise McpError("Вкажіть повний шлях до команди, без ~ і змінних.")
        return command

    def _write(self, edits: list[dict]) -> None:
        self._ask(("config/batchWrite", {"edits": edits, "reloadUserConfig": False}), wait=30.0)

    def _add(self, name: str, scope: str, d: dict) -> None:
        self._write([{"keyPath": f"mcp_servers.{name}", "mergeStrategy": "replace", "value": _theirs(d)}])

    def _swap(self, name: str, scope: str, old: dict, new: dict) -> None:
        """Лише змінені поля: решта (тайм-аути, вимкнені інструменти, режим дозволів) належить людині й лишається."""
        if old["type"] != new["type"]:
            kept = {k: v for k, v in self._defs[name][1].items() if k in _KEEP and v is not None}
            return self._write([{"keyPath": f"mcp_servers.{name}", "mergeStrategy": "replace", "value": {**_theirs(new), **kept}}])
        was, now = _theirs(old), _theirs(new)
        self._write([{"keyPath": f"mcp_servers.{name}.{k}", "mergeStrategy": "replace", "value": now.get(k)} for k in {**was, **now} if was.get(k) != now.get(k)])

    def _drop(self, name: str, scope: str | None) -> None:
        if scope != "user":
            raise McpError("Такого сервера немає.")
        if not _NAME.match(name):      # крапка в назві стала б шляхом до чужого розділу config.toml
            raise McpError("Сервер із такою назвою звідси вилучити не можна: зробіть це в config.toml.")
        self._write([{"keyPath": f"mcp_servers.{name}", "mergeStrategy": "replace", "value": None}])

    def _cli(self, args: list[str], stdin: str | None = None, timeout: float = 90) -> str:
        if not self.own_login:
            raise McpError("Codex працює під окремим користувачем: увійти на сервер чи вийти звідси не можна. Додайте ключ сервера заголовком.")
        rc, out, err = self._runner(args, stdin, timeout)
        if rc != 0:
            raise McpError("Сервер не підтримує входу через браузер." if re.search(r"no authorization support|not support|unsupported", out + err, re.I) else ("Codex не завершив вхід: " if args[0] == "login" else "Codex не завершив вихід: ") + _why(Exception(err or out)) + ".")
        return "" if args[0] == "login" else out

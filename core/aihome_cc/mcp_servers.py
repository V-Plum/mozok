"""Сторонні сервери MCP для агентів (AH-165): перелік, стан, додавання, зміна, вилучення, вхід.

Mozok не тримає власного сховища серверів. Усе, що змінює конфігурацію, робиться офіційним CLI
(`claude mcp list / add-json / remove / login / logout`), тож сесії в Mozok і у VS Code бачать
той самий набір, а секрети лежать там, де їх зберігає CLI.

Читання: стан з'єднання — з `claude mcp list`; будова сервера (тип, команда, аргументи, назви
змінних і заголовків) — із файла конфігурації CLI (`<CLAUDE_CONFIG_DIR>\\.claude.json`, для сервера
проєкту — `.mcp.json`). ЗНАЧЕННЯ змінних і заголовків назовні не віддаються ніколи: інтерфейс
бачить лише назви. При зміні сервера незаповнене значення лишається старим — його підставляє ядро.

Сервери плагінів (`plugin:…`) лише показуються: ними керує сам плагін.
"""
from __future__ import annotations
import json
import os
import pathlib
import re
import subprocess
import threading
import time

from .agents import DEFAULT_CWD, _claude_exe
from .os_process import NO_WINDOW

_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
_SECRETISH = re.compile(r"(?i)(token|secret|password|passwd|api[-_]?key|apikey|auth|bearer|credential)")
TRANSPORTS = ("stdio", "http", "sse")
SCOPES = ("user", "local")
CACHE_SEC = 60
LOGIN_TIMEOUT = 300

# Як CLI називає стан → наш стан. Невідомий текст показуємо як є.
_STATES = (("Connected", "ok"), ("Needs authentication", "auth"), ("Not configured", "off"),
           ("Failed to connect", "fail"), ("Pending approval", "pending"), ("Not checked", "unknown"),
           ("Disabled", "off"))


class McpError(Exception):
    """Помилка з текстом для людини."""


def safe_url(url: str) -> str:
    """URL для показу: значення параметрів і дані входу в адресі приховано."""
    url = re.sub(r"//[^/@\s]+@", "//***@", str(url))
    return re.sub(r"([?&][^=&\s]+)=[^&\s]*", r"\1=***", url)


def safe_args(args: list[str]) -> list[str]:
    """Аргументи для показу: значення після прапорця на кшталт --token і в «ключ=значення» приховано."""
    out, hide = [], False
    for a in args:
        a = str(a)
        if hide:
            out.append("***")
            hide = False
            continue
        m = re.match(r"^(-{1,2}[\w-]+)=(.*)$", a)
        if m and _SECRETISH.search(m.group(1)):
            out.append(m.group(1) + "=***")
        elif a.startswith("-") and _SECRETISH.search(a):
            out.append(a)
            hide = True
        elif re.match(r"^https?://", a):
            out.append(safe_url(a))
        else:
            out.append(a)
    return out


def parse_list(text: str) -> list[dict]:
    """Рядки `ім'я: ціль - стан` із `claude mcp list`."""
    out = []
    for line in text.splitlines():
        line = line.rstrip()
        if ": " not in line or " - " not in line:
            continue
        # Стан починається зі значка («✔ Connected», «- Not configured»); у самій цілі теж буває « - ».
        m0 = re.match(r"^(.*) - ([^\w\s] \S.*)$", line)
        head, status = m0.groups() if m0 else line.rsplit(" - ", 1)
        name, target = head.split(": ", 1)
        name, target = name.strip(), target.strip()
        if not name or name.lower().startswith("checking"):
            continue
        transport = "stdio"
        m = re.search(r"\((HTTP|SSE|WS|WebSocket)\)$", target, re.I)
        if m:
            transport = {"http": "http", "sse": "sse"}.get(m.group(1).lower(), "ws")
            target = target[:m.start()].strip()
        text_ = re.sub(r"^[^\w]+", "", status).strip()
        state = next((s for key, s in _STATES if key.lower() in text_.lower()), "unknown")
        out.append({"name": name, "target": target, "transport": transport, "state": state, "status": text_})
    return out


class McpRegistry:
    """Сервери Claude Code; ті самі дії для Codex — codex_mcp.CodexMcp."""
    NAME = "Claude Code"
    TRANSPORTS, SCOPES = TRANSPORTS, SCOPES

    def __init__(self, log, cwd: str = DEFAULT_CWD, exe: str | None = None, config_dir: str | None = None,
                 runner=None):
        self.log = log
        self.cwd = cwd
        self._exe = exe
        self._config_dir = config_dir
        self._runner = runner or self._run_cli
        self._lock = threading.RLock()
        self._cache: dict | None = None
        self._logins: dict[str, dict] = {}

    # ---- CLI ----
    def exe(self) -> str | None:
        return self._exe or _claude_exe()

    def _run_cli(self, args: list[str], stdin: str | None = None, timeout: float = 90) -> tuple[int, str, str]:
        exe = self.exe()
        if not exe:
            raise McpError("Claude Code не знайдено на цьому комп'ютері.")
        try:
            r = subprocess.run([exe, "mcp", *args], input=stdin, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", cwd=self.cwd, timeout=timeout, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired as e:
            raise McpError("Claude Code не відповів вчасно.") from e
        except OSError as e:
            raise McpError(f"Не вдалося запустити Claude Code: {e}") from e
        return r.returncode, r.stdout or "", r.stderr or ""

    def _cli(self, args: list[str], stdin: str | None = None, timeout: float = 90) -> str:
        rc, out, err = self._runner(args, stdin, timeout)
        if rc != 0:
            msg = (err.strip() or out.strip() or f"код {rc}").splitlines()[-1]
            raise McpError(msg[:300])
        return out

    # ---- будова серверів із файла конфігурації CLI ----
    def _definitions(self) -> dict[str, tuple[str, dict]]:
        """{ім'я: (scope, визначення)} — як записав CLI. Файл не читається — порожньо, без помилки."""
        cfg_dir = self._config_dir or os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~")
        out: dict[str, tuple[str, dict]] = {}

        def take(scope, servers):
            if isinstance(servers, dict):
                for n, d in servers.items():
                    if isinstance(d, dict):
                        out[str(n)] = (scope, d)
        try:
            cfg = json.loads(pathlib.Path(cfg_dir, ".claude.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = {}
        if isinstance(cfg, dict):
            take("user", cfg.get("mcpServers"))
            want = os.path.normcase(os.path.normpath(self.cwd))
            for path, proj in (cfg.get("projects") or {}).items() if isinstance(cfg.get("projects"), dict) else ():
                if os.path.normcase(os.path.normpath(str(path))) == want and isinstance(proj, dict):
                    take("local", proj.get("mcpServers"))
        try:
            take("project", json.loads(pathlib.Path(self.cwd, ".mcp.json").read_text(encoding="utf-8")).get("mcpServers"))
        except (OSError, ValueError, AttributeError):
            pass
        return out

    @staticmethod
    def _transport(d: dict) -> str:
        t = str(d.get("type") or ("http" if d.get("url") else "stdio")).lower()
        return t if t in TRANSPORTS else ("http" if d.get("url") else "stdio")

    def _public(self, row: dict, defs: dict) -> dict:
        name = row["name"]
        plugin = row.get("plugin") or name.startswith("plugin:")
        scope, d = defs.get(name, (None, None))
        out = {"name": name, "state": row["state"], "status": row["status"], "transport": row["transport"],
               "target": safe_url(row["target"]), "scope": "plugin" if plugin else scope,
               "editable": bool(d) and not plugin and scope in self.SCOPES and bool(_NAME.match(name)),
               "removable": not plugin and scope != "project" and (self.NAME == "Claude Code" or bool(_NAME.match(name))),
               "env": [], "headers": [], "command": "", "args": [], "url": ""}
        if d and not plugin:
            out["transport"] = self._transport(d)
            if out["transport"] == "stdio":
                args = [str(a) for a in d.get("args") or []] if isinstance(d.get("args"), list) else []
                out.update(command=str(d.get("command") or ""), args=safe_args(args),
                           env=sorted(d["env"]) if isinstance(d.get("env"), dict) else [])
                out["target"] = " ".join([out["command"], *out["args"]]).strip()
                # Аргумент із прихованим значенням повертати у форму не можна: збереження затерло б справжнє.
                out["args_hidden"] = out["args"] != args
            else:
                out.update(url=safe_url(str(d.get("url") or "")),
                           headers=sorted(d["headers"]) if isinstance(d.get("headers"), dict) else [])
                out["target"] = out["url"]
                out["url_hidden"] = out["url"] != str(d.get("url") or "")
        out["can_login"] = out["transport"] in ("http", "sse") and out["state"] != "off"
        login = self._logins.get(name)
        if login:
            out["login"] = {k: login.get(k) for k in ("started", "done", "ok", "text")}
        return out

    # ---- читання ----
    def list(self, refresh: bool = False) -> dict:
        with self._lock:
            now = time.time()
            if refresh or not self._cache or now - self._cache["checked"] > CACHE_SEC:
                if not self.exe() and self._runner == self._run_cli:
                    return {"available": False, "servers": [], "checked": None, "transports": list(self.TRANSPORTS),
                            "scopes": list(self.SCOPES), "cwd": self.cwd}
                rows = self._rows()
                self._cache = {"rows": rows, "checked": now}
            defs = self._definitions()
            servers = [self._public(r, defs) for r in self._cache["rows"]]
            servers.sort(key=lambda s: (s["scope"] == "plugin", s["name"].lower()))
            return {"available": True, "servers": servers, "checked": self._cache["checked"],
                    "transports": list(self.TRANSPORTS), "scopes": list(self.SCOPES), "cwd": self.cwd}

    def _rows(self) -> list[dict]:
        return parse_list(self._cli(["list"], timeout=120))

    def _fresh(self) -> None:
        """Перед зміною — чинні визначення; тут їх щоразу читають із файла."""

    # ---- зміни ----
    @staticmethod
    def _pairs(raw, what: str) -> dict[str, str]:
        if raw in (None, ""):
            return {}
        if not isinstance(raw, dict):
            raise McpError(f"{what}: очікується перелік «назва — значення».")
        out = {}
        for k, v in raw.items():
            k = str(k).strip()
            if not _KEY.match(k):
                raise McpError(f"{what}: недопустима назва «{k[:40]}».")
            out[k] = "" if v is None else str(v)
        return out

    def _build(self, body: dict, old: dict | None = None) -> dict:
        """Визначення сервера для CLI з того, що прислав інтерфейс. Порожнє значення = лишити старе."""
        transport = str(body.get("transport") or (self._transport(old) if old else "stdio")).lower()
        if transport not in self.TRANSPORTS:
            raise McpError("Codex не підтримує серверів SSE." if transport == "sse" else "Невідомий тип сервера.")
        old = old if old and self._transport(old) == transport else None

        def keep(new: dict[str, str], prev, what: str) -> dict[str, str]:
            prev = prev if isinstance(prev, dict) else {}
            out = {}
            for k, v in new.items():
                if v == "":
                    if k not in prev:
                        raise McpError(f"{what} «{k}»: вкажіть значення.")
                    v = str(prev[k])
                out[k] = v
            return out
        if transport == "stdio":
            command = os.path.expandvars(str(body.get("command") or "").strip().strip('"'))
            if not command:
                raise McpError("Вкажіть команду.")
            args = body.get("args")
            if args is None:                               # не прислано: лишаємо як були (приховані значення)
                args = (old or {}).get("args") or []
            if not isinstance(args, list) or any(not isinstance(a, str) for a in args):
                raise McpError("Аргументи: очікується перелік рядків.")
            d = {"type": "stdio", "command": command, "args": args}
            env = keep(self._pairs(body.get("env"), "Змінна"), (old or {}).get("env"), "Змінна")
            if env:
                d["env"] = env
            return d
        url = body.get("url")
        if url is None and old:
            url = old.get("url")
        url = str(url or "").strip()
        if not re.match(r"^https?://[^\s/]+", url):
            raise McpError("Вкажіть адресу сервера, що починається з http:// або https://.")
        d = {"type": transport, "url": url}
        headers = keep(self._pairs(body.get("headers"), "Заголовок"), (old or {}).get("headers"), "Заголовок")
        if headers:
            d["headers"] = headers
        return d

    def _add(self, name: str, scope: str, d: dict) -> None:
        # Визначення йде через stdin, а не аргументом: значення секретів не світяться в рядку запуску процесу.
        self._cli(["add-json", "-s", scope, name, "-"], stdin=json.dumps(d, ensure_ascii=False))

    def add(self, body: dict) -> dict:
        name = str(body.get("name") or "").strip()
        if not _NAME.match(name):
            raise McpError("Назва: лише латинські літери, цифри, дефіс і підкреслення.")
        scope = str(body.get("scope") or "user")
        if scope not in self.SCOPES:
            raise McpError("Codex не має серверів для одного проєкту: вони спільні для всіх." if scope in SCOPES else "Невідома область.")
        with self._lock:
            self._fresh()
            if name in self._definitions():
                raise McpError(f"Сервер «{name}» уже є.")
            self._add(name, scope, self._build(body))
            self._cache = None
        return {"name": name, "scope": scope}

    def update(self, name: str, body: dict) -> dict:
        with self._lock:
            self._fresh()
            scope, old = self._definitions().get(name, (None, None))
            if not old or scope not in self.SCOPES or name.startswith("plugin:") or not _NAME.match(name):
                raise McpError("Цей сервер звідси змінити не можна. Вилучіть його й додайте заново.")
            new = self._build(body, old)
            if new == old:
                return {"name": name, "scope": scope, "changed": False}
            try:
                self._swap(name, scope, old, new)
            finally:
                self._cache = None
        return {"name": name, "scope": scope, "changed": True}

    def _swap(self, name: str, scope: str, old: dict, new: dict) -> None:
        self._cli(["remove", name, "-s", scope])
        try:
            self._add(name, scope, new)
        except McpError as e:
            try:                                           # нове не прийнялось — повернути, як було
                self._add(name, scope, old)
            except McpError as e2:
                self.log.error("mcp: сервер «%s» вилучено, а повернути не вдалося: %s", name, e2)
                raise McpError(f"Зміну не прийнято ({e}), і старий запис не повернувся. Додайте сервер заново.") from e
            raise

    def _drop(self, name: str, scope: str | None) -> None:
        self._cli(["remove", name] + (["-s", scope] if scope in SCOPES else []))

    def remove(self, name: str) -> dict:
        if name.startswith("plugin:"):
            raise McpError("Сервером плагіна керує сам плагін.")
        with self._lock:
            self._fresh()
            scope = self._definitions().get(name, (None, None))[0]
            if scope == "project":
                raise McpError("Сервер записано у файлі проєкту .mcp.json — правте його там." if self.NAME == "Claude Code" else
                               "Сервер записано у файлі проєкту .codex/config.toml — правте його там.")
            self._drop(name, scope)
            self._cache = None
            self._logins.pop(name, None)
        return {"name": name, "scope": scope}

    def logout(self, name: str) -> None:
        self._cli(["logout", name])
        with self._lock:
            self._cache = None
            self._logins.pop(name, None)

    def login(self, name: str) -> dict:
        """Вхід на сервер: CLI відкриває сторінку входу в браузері цього комп'ютера й чекає на неї.

        Іде у фоні до LOGIN_TIMEOUT; чим скінчилось — у полі `login` сервера в переліку.
        """
        with self._lock:
            cur = self._logins.get(name)
            if cur and not cur.get("done"):
                return cur
            if not any(r["name"] == name for r in (self._cache or {}).get("rows", [])) and name not in self._definitions():
                raise McpError("Такого сервера немає.")
            state = {"started": time.time(), "done": None, "ok": None, "text": ""}
            self._logins[name] = state

        def work():
            try:
                out = self._cli(["login", name], timeout=LOGIN_TIMEOUT)
                state.update(ok=True, text=(out.strip().splitlines() or [""])[-1][:200])
            except McpError as e:
                state.update(ok=False, text=str(e))
            except Exception as e:      # noqa: BLE001 — потік не має права впасти мовчки
                state.update(ok=False, text=repr(e)[:200])
            state["done"] = time.time()
            with self._lock:
                self._cache = None
        threading.Thread(target=work, name=f"mcp-login-{name}", daemon=True).start()
        return state

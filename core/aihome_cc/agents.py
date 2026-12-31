"""Агенти (AH-157): провайдери, вкладки власника й зв'язок із хостом терміналів.

Ядро саме сесій не тримає — їх тримає окремий процес `ptyhost.py`, щоб перезапуск ядра не вбивав
Jarvis і вкладки. Тут: хто такі провайдери (Claude Code, Codex, PowerShell, своя команда), які
вкладки відкрив власник (state/agent_tabs.json), підняття хоста, відновлення вкладок після
перезапуску комп'ютера і запуск Jarvis у хості замість окремого вікна консолі.

Сталі сесії (вимога власника 25.12.2026): кожна сесія має свій id розмови (UUID) і назву, що не
міняються. Перший запуск — `claude --session-id <uuid> --name <назва>`, кожен наступний (після
перезавантаження, перезапуску наглядачем) — `claude --resume <uuid>`: та сама розмова з тим самим
контекстом. Так інші сесії (Jarvis через ListAgents / SendMessage) завжди знають, хто є хто.
Це стосується й Jarvis: його id лежить у state/agent_jarvis.json.

Агент працює під підпискою власника: запускається офіційний CLI, вхід робить він сам.
Жодних API-ключів і власного OAuth тут немає.
"""
from __future__ import annotations
import base64
import glob
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

from . import OWNER_KEY, owner as owner_mod, paths
from . import agent_guard, agent_roles, agent_status, ptyhost

_TABS = paths.STATE / "agent_tabs.json"
_JARVIS_STATE = paths.STATE / "agent_jarvis.json"
JARVIS_ID = "jarvis"
# Стоп-кран: у домі зі своїм наглядачем — його файл, інакше — у теці даних Mozok.
JARVIS_KILL = paths.house("watchdog", "jarvis_m2.KILL") if paths.house("watchdog").is_dir() else paths.STATE / "assistant.paused"
DEFAULT_CWD = str(paths.HOUSE or pathlib.Path.home())
MAX_TABS = 8

_STATUS_DIR = agent_status.DIR
MODELS = ("fable", "opus", "sonnet", "haiku")              # псевдоніми CLI: завжди найновіша модель родини
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Режими дозволів для запуску з вікна. bypassPermissions і dontAsk сюди свідомо не входять.
MODES = ("manual", "acceptEdits", "plan", "auto")

_DETACHED = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
_BREAKAWAY = 0x01000000                       # CREATE_BREAKAWAY_FROM_JOB


class AgentError(Exception):
    """Помилка з текстом для людини."""


def _claude_exe() -> str | None:
    p = os.path.expandvars(r"%USERPROFILE%\.local\bin\claude.exe")
    if os.path.exists(p):
        return p
    c = sorted(glob.glob(os.path.expandvars(
        r"%USERPROFILE%\.vscode\extensions\anthropic.claude-code-*\resources\native-binary\claude.exe")))
    return c[-1] if c else shutil.which("claude")


def _version_key(path: str) -> list[int]:
    """Числа з назви теки розширення: 1.10 новіше за 1.9."""
    return [int(n) for n in re.findall(r"\d+", os.path.basename(path))]


def codex_exe(wrapper: bool = False) -> str | None:
    """Офіційний CLI Codex: із PATH або з розширення VS Code. Розмові потрібен сам exe — обгортку npm (.cmd) Windows
    запускає через cmd, і зупинка обгортки лишила б справжній процес жити; wrapper=True — терміналові згодиться й вона."""
    found = shutil.which("codex")
    if found and not found.lower().endswith((".cmd", ".bat", ".ps1")):
        return found
    if found:
        inner = glob.glob(os.path.join(glob.escape(os.path.dirname(found)), "node_modules", "@openai", "**", "codex.exe"), recursive=True)
        if inner or wrapper:
            return inner[0] if inner else found
    root = os.path.expandvars(r"%USERPROFILE%\.vscode\extensions")
    for folder in sorted(glob.glob(os.path.join(glob.escape(root), "openai.chatgpt-*")), key=_version_key, reverse=True):
        exe = sorted(glob.glob(os.path.join(glob.escape(folder), "bin", "windows-*", "codex.exe")))
        if exe:
            return exe[0]
    return None


def claude_session_args(session: str, name: str, config_dir: str | None = None) -> tuple[list[str], bool]:
    """Аргументи сталої сесії Claude Code і ознака «продовження».

    Розмова вже є на диску (файл <uuid>.jsonl у теці проєктів; дивимось лише на назву файла) —
    `--resume`, інакше `--session-id`: з наявним id другий варіант CLI відхиляє, а перший без
    розмови не має що продовжувати.
    """
    cfg = config_dir or os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser(r"~\.claude")
    exists = bool(glob.glob(os.path.join(glob.escape(cfg), "projects", "*", session + ".jsonl")))
    return (["--resume", session] if exists else ["--session-id", session]) + ["--name", name], exists


_GUARD_LOCK = threading.Lock()


def _py() -> str:
    exe = pathlib.Path(sys.executable).with_name("python.exe")
    return str(exe if exe.exists() else sys.executable)


def guard_hook(errand_root: str | None = None, undo_dir: str | None = None, role: str = "") -> dict:
    """Хук PreToolUse: агент не читає й не пише файли з ключами Mozok (agent_guard.py). Діє в усіх режимах дозволів.
    errand_root — тека доручення (AH-244): хук ще й не дає правити файли поза нею."""
    command = f'"{_py()}" "{pathlib.Path(agent_guard.__file__).resolve()}" "{paths.STATE}"'
    if errand_root:                     # base64: шлях не має залежати від того, якою оболонкою CLI запускає хук
        command += " --errand " + base64.urlsafe_b64encode(str(errand_root).encode("utf-8")).decode("ascii")
    if undo_dir:                        # AH-225: куди класти копії файлів перед правками
        command += " --undo " + base64.urlsafe_b64encode(str(undo_dir).encode("utf-8")).decode("ascii")
    if role:                            # AH-235: чого роль не має, хук не пропускає
        command += " --role " + role
    return {"matcher": "*", "hooks": [{"type": "command", "timeout": 30 if errand_root or role else 5, "command": command}]}      # не встиг — CLI вважає це згодою: дорученню часу більше


def guard_selftest() -> str | None:
    """Чи справді хук відмовляє: запуск тією самою командою, яку отримують сесії. None — так; інакше — що не так.
    Хук, який не запускається, для CLI не помилка — агент просто працює без запобіжника, тож перевіряємо самі."""
    # Через CreateProcess, не через оболонку CLI; той самий вигляд команди мають хуки рядка стану, які працюють у сесіях.
    probe = json.dumps({"tool_name": "Read", "tool_input": {"file_path": str(paths.STATE / agent_guard.STATE_FILES[0])}})
    try:
        p = subprocess.run(guard_hook()["hooks"][0]["command"], input=probe.encode(), capture_output=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as e:
        return repr(e)
    return None if p.returncode == 2 else f"код {p.returncode}: {p.stderr.decode('utf-8', 'replace')[:200]}"


# Інструменти CLI, що виконують команди оболонки. Правило «питати» у файлі налаштувань доручення переважає правило
# «дозволяти» з налаштувань користувача (перевірено наживо: core/tools/errand_ask_live.py, Claude Code 2.1.358).
ERRAND_ASK = ("Bash", "PowerShell", "Monitor", "WebFetch", "WebSearch")      # другий рубіж на випадок, коли хук не встиг; перший — хук: він питає про все, крім agent_guard.ERRAND_SAFE


def guard_settings(directory: pathlib.Path | None = None, errand_root: str | None = None, undo_dir: str | None = None, chat: str = "", role: str = "") -> str:
    """Файл `--settings` лише із запобіжником — для розмов, яким рядок стану не потрібен.
    Доручення має свій файл (за текою): його хук знає, де дорученню можна правити. Розмова з копіями перед правками
    (AH-225) — свій файл на розмову, окремий для звичайного ходу й для доручення: CLI може перечитати налаштування
    на льоту, тож запущене доручення не має побачити файл без своїх обмежень."""
    directory = directory or _STATUS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    if chat:
        name = f"guard.{chat}" + (".errand" if errand_root else "")
    else:
        name = "guard.errand." + hashlib.sha256(os.path.normcase(str(errand_root)).encode("utf-8")).hexdigest()[:12] if errand_root else "guard"
    path = directory / f"{name}.settings.json"
    hooks = {"PreToolUse": [guard_hook(errand_root, undo_dir, role)]}
    if undo_dir:                        # після правки, що відбулась, — відбиток того, що агент лишив (AH-225)
        after = f'"{_py()}" "{pathlib.Path(agent_guard.__file__).resolve()}" "{paths.STATE}" --undo-after ' + base64.urlsafe_b64encode(str(undo_dir).encode("utf-8")).decode("ascii")
        hooks["PostToolUse"] = [{"matcher": "|".join(sorted(agent_guard.WRITERS)), "hooks": [{"type": "command", "timeout": 5, "command": after}]}]
    cfg: dict = {"hooks": hooks, "disableAllHooks": False}      # інакше таке в налаштуваннях проєкту чи користувача вимкнуло б і наш хук
    if errand_root:                     # AH-276: кожна команда оболонки в дорученні йде на запит дозволу, навіть якщо
        cfg["permissions"] = {"ask": list(ERRAND_ASK)}      # користувач у власних налаштуваннях Claude Code дозволив її наперед
    if role:
        extra = agent_roles.permissions(role)
        cfg["permissions"] = {k: list(dict.fromkeys([*(cfg.get("permissions") or {}).get(k, []), *extra.get(k, [])])) for k in {*(cfg.get("permissions") or {}), *extra}}
    text = json.dumps(cfg, ensure_ascii=False)
    with _GUARD_LOCK:                   # кілька розмов стартують разом: CLI не має побачити файл наполовину записаним
        try:
            same = path.read_text(encoding="utf-8") == text
        except (OSError, ValueError):
            same = False
        if not same:
            tmp = path.with_name(f"{name}.settings.{os.getpid()}.tmp")
            try:
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(path)
            except OSError:             # файл саме читає запущений CLI: лишаємо попередній, старт розмови не зриваємо
                if not path.exists() or role:      # розмова з роллю не стартує з файлом, де ролі може не бути
                    raise
                if errand_root:         # ...але доручення не стартує з файлом без свого правила «питати» (лишився від старішої версії)
                    try:
                        old = json.loads(path.read_text(encoding="utf-8"))
                        kept = set(ERRAND_ASK) <= set((old.get("permissions") or {}).get("ask") or [])
                    except (OSError, ValueError, AttributeError):
                        kept = False
                    if not kept:
                        raise
    return str(path)


def status_settings(key: str, base: dict | None = None, directory: pathlib.Path | None = None) -> str:
    """Файл налаштувань для `--settings`: рядок стану й хуки, що ведуть state/agents/<ключ>.json.

    Діє лише на цю сесію; спільний .claude\\settings.json не чіпаємо, його хуки працюють далі.
    `base` — налаштування, які сесія вже мала у своєму файлі (Jarvis): доповнюємо, не затираємо.
    """
    exe = pathlib.Path(sys.executable).with_name("python.exe")
    cmd = f'"{exe if exe.exists() else sys.executable}" "{pathlib.Path(agent_status.__file__).resolve()}"'
    cfg = dict(base or {})
    cfg["statusLine"] = {"type": "command", "command": f"{cmd} status {key}"}
    hooks = dict(cfg.get("hooks") or {})
    try:                                 # версія CLI — з попереднього запуску цієї сесії; невідома — подію не просимо
        seen = json.loads(((directory or _STATUS_DIR) / f"{key}.json").read_text(encoding="utf-8")).get("version")
        fresh = tuple(int(x) for x in str(seen).split(".")[:3]) >= agent_status.INTERRUPT_FROM
    except (OSError, ValueError, AttributeError):
        fresh = False
    for ev in agent_status.EVENTS + ((agent_status.INTERRUPT,) if fresh else ()):
        hooks[ev] = list(hooks.get(ev) or []) + [
            {"hooks": [{"type": "command", "command": f"{cmd} hook {key}", "timeout": 5}]}]
    hooks["PreToolUse"] = list(hooks.get("PreToolUse") or []) + [guard_hook()]
    cfg.update(hooks=hooks, disableAllHooks=False)
    directory = directory or _STATUS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{key}.settings.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _pick(value, allowed) -> str:
    v = str(value or "").strip()
    if v and v not in allowed:
        raise AgentError("Невідоме значення параметра сесії.")
    return v


def _wrap(path: str) -> list[str]:
    """.cmd/.bat ConPTY напряму не запускає — через cmd /c."""
    return ["cmd.exe", "/c", path] if path.lower().endswith((".cmd", ".bat")) else [path]


class AgentRegistry:
    def __init__(self, log, port: int = ptyhost.DEFAULT_PORT, tabs_path: pathlib.Path = _TABS,
                 spawn_host: bool = True, status_dir: pathlib.Path = _STATUS_DIR):
        self.log = log
        self.kit = None                                # AH-184: скіли й сервер MCP для агентів; ставить ядро
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self._host_boot = ""          # мітка запуску хоста для підпису власника (AH-253)
        self._warned_keyless = False
        self._tabs_path = tabs_path
        self._spawn_host = spawn_host
        self._status_dir = status_dir
        self._lock = threading.RLock()
        self._host_started: float | None = None      # «started» хоста, для якого вкладки вже відновлено
        self._last_spawn = 0.0
        try:
            raw = json.loads(tabs_path.read_text(encoding="utf-8"))
            self._tabs: list[dict] = [t for t in raw if isinstance(t, dict) and t.get("id")]
        except (OSError, ValueError):
            self._tabs = []

    # ---- провайдери ----
    def providers(self) -> list[dict]:
        claude, codex = _claude_exe(), codex_exe(wrapper=True)
        return [
            {"id": "claude", "title": "Claude Code", "available": bool(claude), "restores": True,
             "summary": "Офіційний CLI під вашою підпискою. Розмова відновлюється після перезапуску."},
            {"id": "codex", "title": "Codex", "available": bool(codex), "restores": False,
             "summary": "Офіційний CLI OpenAI під вашою підпискою."},
            {"id": "shell", "title": "PowerShell", "available": True, "restores": False,
             "summary": "Звичайний термінал у теці проєкту."},
            {"id": "custom", "title": "Своя команда", "available": True, "restores": False,
             "summary": "Будь-яка програма командного рядка."},
        ]

    def _argv(self, tab: dict, restore: bool) -> list[str]:
        prov = tab["provider"]
        if prov == "claude":
            exe = _claude_exe()
            if not exe:
                raise AgentError("Claude Code не знайдено на цьому комп'ютері.")
            argv = [exe] + claude_session_args(tab["session"], tab["title"])[0]
            argv += ["--settings", status_settings(tab["id"], directory=self._status_dir)]
            for flag, key in (("--model", "model"), ("--effort", "effort"), ("--permission-mode", "mode")):
                if tab.get(key):
                    argv += [flag, tab[key]]
            if self.kit is not None:
                argv += self.kit.claude_args(mcp_file=self._status_dir / f"{tab['id']}.mcp.json")
            return argv
        if prov == "codex":
            exe = codex_exe(wrapper=True)
            if not exe:
                raise AgentError("Codex не знайдено на цьому комп'ютері.")
            return _wrap(exe) + (self.kit.codex_args() if self.kit is not None else [])
        if prov == "shell":
            return ["powershell.exe", "-NoLogo"]
        if prov == "custom":
            try:
                argv = shlex.split(tab.get("command") or "", posix=False)
            except ValueError as e:
                raise AgentError(f"Не вдалося розібрати команду: {e}") from e
            argv = [a.strip('"') for a in argv]
            if not argv:
                raise AgentError("Вкажіть команду.")
            found = shutil.which(argv[0]) or argv[0]
            return _wrap(found) + argv[1:]
        raise AgentError("Невідомий провайдер.")

    # ---- хост ----
    def _token(self) -> str:
        return ptyhost.TOKEN_FILE.read_text(encoding="ascii").strip()

    def sign_host(self, method: str, target: str, body: bytes = b"", fresh: bool = False) -> str:
        """Підпис власника для хоста (AH-253): той самий ключ оболонки, мітка запуску — хостова, з його /info.
        Без ключа (ядро без оболонки) — порожньо, хост тоді теж без ключа."""
        if not OWNER_KEY:
            return ""
        if fresh or not self._host_boot:
            try:
                info = self._call("/info", timeout=2.0)
            except AgentError:
                info = {}
            self._host_boot = str(info.get("boot") or "")
            if info and not info.get("signed") and not self._warned_keyless:
                self._warned_keyless = True      # хост підняли без оболонки: він приймає сам токен, поки його не перезапустять
                self.log.warning("агенти: хост терміналів працює без ключа власника (запущений без оболонки Mozok) — "
                                 "керувати терміналами можна за самим токеном із файлу, доки хост не перезапущено")
        return owner_mod.sign(OWNER_KEY, "host", self._host_boot, method, target, body)

    def _call(self, path: str, body: dict | None = None, timeout: float = 6.0, _again: bool = False):
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Authorization": "Bearer " + self._token(), "Content-Type": "application/json"}
        if data is not None:
            sign = self.sign_host("POST", path, data, fresh=_again)
            if sign:
                headers[owner_mod.HEADER] = sign
        req = urllib.request.Request(self.url + path, data=data, headers=headers, method="GET" if body is None else "POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error") or str(e.code)
            except ValueError:
                msg = str(e.code)
            if e.code == 403 and msg == "owner_key" and data is not None and not _again:
                return self._call(path, body, timeout, _again=True)      # хост перезапускався: у нього нова мітка
            raise AgentError(msg) from e
        except OSError as e:
            raise AgentError("Хост терміналів не відповідає.") from e

    def host_info(self) -> dict | None:
        try:
            return self._call("/info", timeout=2.0)
        except AgentError:
            return None

    def ensure_host(self) -> dict | None:
        """Хост працює? Ні — підняти відчепленим процесом без вікна. Повертає /info або None."""
        info = self.host_info()
        if info or not self._spawn_host:
            return info
        with self._lock:
            # Щойно пробували — процеси не плодимо, але й не здаємось: хост міг іще не встигнути піднятись.
            # Без цього другий, хто спитав на старті (наглядач Jarvis), діставав «не працює» й запускав
            # Jarvis запасним шляхом — у вікні консолі (26.12.2026).
            fresh = time.time() - self._last_spawn < 20
            if not fresh:
                self._last_spawn = time.time()
        if fresh:
            return self._await_host(max(0.0, 12 - (time.time() - self._last_spawn)))      # лише поки хост іще може підніматись
        with self._lock:
            exe = pathlib.Path(sys.executable).with_name("pythonw.exe")
            cmd = [str(exe if exe.exists() else sys.executable), "-m", "aihome_cc.ptyhost", str(self.port)]
            # Під оболонкою Mozok (AH-177) хост має лишатись у її зв'язці процесів і закриватись разом із нею.
            in_job = os.environ.get("MOZOK_JOB") == "1"
            for flags in ((_DETACHED,) if in_job else (_DETACHED | _BREAKAWAY, _DETACHED)):
                try:
                    # Ключ власника хост отримує так само, як ядро: через оточення, і одразу його звідти прибирає.
                    subprocess.Popen(cmd, cwd=str(paths.CODE), creationflags=flags, close_fds=True,
                                     env=dict(os.environ, MOZOK_OWNER_KEY=OWNER_KEY) if OWNER_KEY else None,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    break
                except OSError as e:      # вихід із job-об'єкта задачі заборонено — пробуємо без нього
                    err = e
            else:
                self.log.warning("агенти: хост терміналів не стартував (%r)", err)
                return None
        info = self._await_host()
        if info:
            self.log.info("агенти: хост терміналів піднято (pid %s, порт %s)", info["pid"], self.port)
        else:
            self.log.warning("агенти: хост терміналів не відповів після запуску")
        return info

    def _await_host(self, seconds: float = 12) -> dict | None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            time.sleep(0.25)
            info = self.host_info()
            if info:
                return info
        return None

    # ---- вкладки ----
    def _save(self):
        self._tabs_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._tabs_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._tabs, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self._tabs_path)

    def _tab(self, tid: str) -> dict:
        for t in self._tabs:
            if t["id"] == tid:
                return t
        raise KeyError(tid)

    def _start(self, tab: dict, restore: bool) -> dict:
        if tab["provider"] == "claude":
            # Новий процес: хід, субагенти й режим дозволів попереднього запуску більше не дійсні.
            path = self._status_dir / f"{tab['id']}.json"
            try:
                old = json.loads(path.read_text(encoding="utf-8"))
                old.update(working=False, since=None, attention=None, subagents={}, tasks=[], mode=None, turns=0)
                path.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
            except (OSError, ValueError, AttributeError):
                pass
        return self._call("/sessions", {
            "id": tab["id"], "title": tab["title"], "argv": self._argv(tab, restore),
            "cwd": tab.get("cwd") or DEFAULT_CWD,
            "env": {"MOZOK_AGENT": tab["title"]},      # ім'я, яким сесію підписує MCP Mozok у запитах
            "meta": {"provider": tab["provider"], "tab": True, "session": tab.get("session")}})

    def open(self, provider: str, title: str = "", cwd: str = "", command: str = "",
             model: str = "", effort: str = "", mode: str = "", once: bool = False) -> dict:
        """once — разова команда (встановлення, вхід): після перезапуску хоста не повторюється."""
        model, effort, mode = _pick(model, MODELS), _pick(effort, EFFORTS), _pick(mode, MODES)
        prov = next((p for p in self.providers() if p["id"] == provider), None)
        if prov is None:
            raise AgentError("Невідомий провайдер.")
        if not prov["available"]:
            raise AgentError(f"{prov['title']} не знайдено на цьому комп'ютері.")
        cwd = (cwd or DEFAULT_CWD).strip().strip('"')
        if not os.path.isdir(cwd):
            raise AgentError("Такої теки немає.")
        with self._lock:
            if len(self._tabs) >= MAX_TABS:
                raise AgentError("Відкрито забагато вкладок. Закрийте зайві.")
            if not self.ensure_host():
                raise AgentError("Хост терміналів не запустився. Подробиці — logs\\ptyhost.log.")
            n = 1 + sum(1 for t in self._tabs if t["provider"] == provider)
            tab = {"id": "t" + uuid.uuid4().hex[:8], "provider": provider,
                   "title": " ".join(title.split())[:40] or (prov["title"] + (f" {n}" if n > 1 else "")),
                   "cwd": cwd, "command": command.strip() if provider == "custom" else "",
                   "session": str(uuid.uuid4()), "created": time.time()}
            if once:
                tab["once"] = True
            if provider == "claude":
                tab.update(model=model, effort=effort, mode=mode)
            (self._status_dir / f"{tab['id']}.json").unlink(missing_ok=True)
            sess = self._start(tab, restore=False)
            self._tabs.append(tab)
            self._save()
            return sess

    def reopen(self, tid: str) -> dict:
        """Завершену вкладку відкрити знову (Claude Code — з тією самою розмовою)."""
        with self._lock:
            tab = self._tab(tid)
            if not self.ensure_host():
                raise AgentError("Хост терміналів не запустився.")
            return self._start(tab, restore=True)

    def close(self, tid: str) -> str:
        with self._lock:
            tab = self._tab(tid)
            try:
                self._call(f"/sessions/{tid}/kill", {})
            except AgentError:
                pass                                   # сесії в хості вже немає — лишилось забути вкладку
            self._remove_dead(tid)
            for suffix in (".json", ".settings.json", ".lock"):
                (self._status_dir / (tid + suffix)).unlink(missing_ok=True)
            self._tabs.remove(tab)
            self._save()
            return tab["title"]

    def set_options(self, tid: str, model=None, effort=None, mode=None) -> list[str]:
        """Змінити модель, зусилля чи режим дозволів вкладки Claude Code.

        Вибране зберігається у вкладці й подається прапорцями запуску. Жива сесія для цього
        перезапускається з тією самою розмовою (`--resume`) — секунди, і лише коли вона вільна
        й не має фонових завдань. Команди `/model` і `/effort` у сесію НЕ набираємо: CLI записує
        їх вибір як типовий для всіх нових сесій у спільний .claude\\settings.json (перевірено
        25.12.2026 — тест змінив типову модель власника). Повертає, що зроблено; «:later» —
        сесія не запущена, діятиме з наступного запуску.
        """
        with self._lock:
            tab = self._tab(tid)
            if tab["provider"] != "claude":
                raise AgentError("Ці параметри є лише в сесій Claude Code.")
            want = {}
            for key, value, allowed in (("model", model, MODELS), ("effort", effort, EFFORTS), ("mode", mode, MODES)):
                if value is not None and _pick(value, allowed) != (tab.get(key) or ""):
                    want[key] = _pick(value, allowed)
            if not want:
                return []
            try:
                sess = next((s for s in self._call("/sessions")["sessions"] if s["id"] == tid), None)
            except AgentError:
                sess = None
            alive = bool(sess and sess.get("alive"))
            if alive:
                st = self._status(tid, True) or {}
                if st.get("working") or st.get("subagents") or st.get("tasks"):
                    raise AgentError("Сесія зараз працює. Змініть, коли вона закінчить хід і фонові завдання.")
            tab.update(want)
            self._save()
            if alive:
                self._call(f"/sessions/{tid}/kill", {})
                self._remove_dead(tid)
                self._start(tab, restore=True)
            return [k + ("" if alive else ":later") for k in want]

    def _status(self, key: str, alive: bool, tab: dict | None = None) -> dict | None:
        """Стан сесії зі збирача (agent_status.py). Немає файла — сесія ще нічого не повідомила.

        До першого ходу після запуску CLI показує в рядку стану модель із попереднього запуску
        розмови, а режиму дозволів не повідомляє зовсім — тоді беремо те, з чим вкладку запущено.
        """
        try:
            st = json.loads((self._status_dir / f"{key}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(st, dict):
            return None
        subs = st.get("subagents") if alive and isinstance(st.get("subagents"), dict) else {}
        if alive and tab and not st.get("turns"):
            if tab.get("model") and tab["model"] not in str((st.get("model") or {}).get("id") or ""):
                st["model"] = {"id": tab["model"], "name": tab["model"].capitalize()}
            st["effort"] = tab.get("effort") or st.get("effort")
            st["mode"] = st.get("mode") or tab.get("mode") or None
        return {"model": st.get("model"), "effort": st.get("effort"), "mode": st.get("mode") if alive else None,
                "fast": bool(st.get("fast")), "context": st.get("context"), "cost": st.get("cost"),
                "version": st.get("version"), "working": bool(alive and st.get("working")),
                "since": st.get("since"), "attention": st.get("attention") if alive else None,
                "subagents": [dict(v, id=k) for k, v in subs.items() if isinstance(v, dict)],
                "tasks": len(st.get("tasks") or []) if alive else 0, "updated": st.get("updated")}

    def limits(self) -> dict | None:
        """Ліміти підписки, як їх востаннє повідомила будь-яка сесія: [{id, used, resets_at}]."""
        try:
            d = json.loads((self._status_dir / "_limits.json").read_text(encoding="utf-8"))
            now = time.time()
            order = {"five_hour": 0, "seven_day": 1}
            items = [{"id": k, "used": v["used"], "resets_at": v.get("resets_at"),
                      "expired": bool(v.get("resets_at") and v["resets_at"] < now)}
                     for k, v in d["limits"].items()]
            items.sort(key=lambda i: (order.get(i["id"], 9), i["id"]))
            return {"items": items, "updated": d.get("updated")} if items else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def _remove_dead(self, sid: str):
        for _ in range(20):                            # дочекатись, поки хост помітить кінець процесу
            try:
                self._call(f"/sessions/{sid}/remove", {})
                return
            except AgentError as e:
                if "unknown session" in str(e) or "не відповідає" in str(e):
                    return
                time.sleep(0.2)

    def restore_after_host_start(self) -> int:
        """Хост новий (комп'ютер перезавантажили) — підняти збережені вкладки. Викликає двигун."""
        info = self.ensure_host()
        if not info:
            return 0
        with self._lock:
            if self._host_started == info["started"]:
                return 0
            self._host_started = info["started"]
            try:
                live = {s["id"] for s in self._call("/sessions")["sessions"]}
            except AgentError:
                return 0
            done = 0
            self._tabs = [t for t in self._tabs if not t.get("once") or t["id"] in live]
            for tab in self._tabs:
                if tab["id"] in live:
                    continue
                try:
                    self._start(tab, restore=True)
                    done += 1
                except AgentError as e:
                    self.log.warning("агенти: вкладку «%s» не відновлено: %s", tab["title"], e)
            if done:
                self.log.info("агенти: відновлено вкладок: %d", done)
            return done

    # ---- Jarvis ----
    def launch_jarvis(self, argv: list[str], env: dict, cwd: str, title: str = "Jarvis") -> None:
        """Запуск Jarvis у хості терміналів. Кидає виняток — наглядач піде запасним шляхом (консоль)."""
        if not self.ensure_host():
            raise AgentError("хост терміналів не працює")
        try:
            st = json.loads(_JARVIS_STATE.read_text(encoding="utf-8"))
            session = str(uuid.UUID(st["session"]))
        except (OSError, ValueError, KeyError, TypeError):
            session = None
        # Попередня спроба продовжити розмову вмерла за хвилину — розмова не піднімається
        # (зіпсований файл тощо). Щоб не крутитись у колі, починаємо нову зі свіжим id.
        try:
            old = next((s for s in self._call("/sessions")["sessions"] if s["id"] == JARVIS_ID), None)
        except AgentError:
            old = None
        if (session and old and not old["alive"] and old["meta"].get("resumed")
                and (old["ended"] or 0) - old["started"] < 60):
            self.log.warning("агенти: розмова Jarvis %s не продовжилась — починаю нову", session)
            session = None
        if session is None:
            session = str(uuid.uuid4())
            _JARVIS_STATE.write_text(json.dumps({"session": session, "created": time.time()}), encoding="utf-8")
        args, resumed = claude_session_args(session, title, env.get("CLAUDE_CONFIG_DIR"))
        argv = list(argv)
        try:      # рядок стану й хуки збирача — доповненням до власного файла налаштувань Jarvis
            i = argv.index("--settings")
            base = json.loads(pathlib.Path(argv[i + 1]).read_text(encoding="utf-8"))
            argv[i + 1] = status_settings(JARVIS_ID, base if isinstance(base, dict) else {}, self._status_dir)
        except (ValueError, IndexError, OSError) as e:
            self.log.warning("агенти: стан Jarvis не збиратиметься (%r)", e)
        try:
            self._call(f"/sessions/{JARVIS_ID}/remove", {})      # стару завершену сесію прибрати
        except AgentError:
            pass
        self._call("/sessions", {"id": JARVIS_ID, "title": title, "argv": argv[:1] + args + argv[1:],
                                 "cwd": cwd, "env": dict(env, MOZOK_AGENT=title), "cols": 140, "rows": 40,
                                 "meta": {"provider": "claude", "permanent": True, "session": session,
                                          "resumed": resumed}})
        self.log.info("агенти: Jarvis у хості терміналів, розмова %s (%s)", session,
                      "продовжено" if resumed else "нова")

    def stop_jarvis(self) -> list[str]:
        """Зупинити процес Jarvis, де б він не працював (хост чи стара консоль). Підніме наглядач."""
        if not paths.house("watchdog", "jarvis_mark2_supervisor.py").is_file():
            try:
                self._call(f"/sessions/{JARVIS_ID}/kill", {})
            except AgentError:
                pass
            return []
        wd = str(paths.house("watchdog"))
        if wd not in sys.path:
            sys.path.insert(0, wd)
        import jarvis_mark2_supervisor as js
        pids = js.session_pids()
        js.kill_pids(pids)
        js.touch_hb()
        return pids

    def jarvis_alive(self) -> bool:
        return any(s["id"] == JARVIS_ID and s["alive"] for s in self._call("/sessions")["sessions"])

    helper_name = staticmethod(lambda: "Jarvis")         # AH-183: ім'я помічника; None — його не налаштовано

    def jarvis_paused(self) -> bool:
        return JARVIS_KILL.exists()

    def set_jarvis_paused(self, paused: bool) -> None:
        if paused:
            JARVIS_KILL.write_text("пауза з застосунку Mozok\n", encoding="utf-8")
        else:
            JARVIS_KILL.unlink(missing_ok=True)

    # ---- для інтерфейсу ----
    def describe(self) -> dict:
        info = self.host_info()
        sessions: list[dict] = []
        if info:
            try:
                sessions = self._call("/sessions")["sessions"]
            except AgentError:
                info = None
        by_id = {s["id"]: s for s in sessions}
        out = []
        j = by_id.get(JARVIS_ID)
        if j:
            out.append(dict(j, kind="jarvis", provider="claude", cwd=DEFAULT_CWD,
                            session=j["meta"].get("session"),
                            status=self._status(JARVIS_ID, bool(j.get("alive")))))
        with self._lock:
            for tab in self._tabs:
                s = by_id.get(tab["id"])
                base = {"id": tab["id"], "title": tab["title"], "kind": "tab", "provider": tab["provider"],
                        "session": tab["session"] if tab["provider"] == "claude" else None,
                        "cwd": tab["cwd"], "restores": tab["provider"] == "claude"}
                if tab["provider"] == "claude":
                    base.update(model=tab.get("model") or "", effort=tab.get("effort") or "",
                                mode=tab.get("mode") or "",
                                status=self._status(tab["id"], bool(s and s.get("alive")), tab))
                out.append(dict(s, **base) if s else dict(base, alive=False, missing=True, pid=None,
                                                          started=tab["created"], ended=None, exit_code=None))
        return {"host": {"ok": bool(info), "url": self.url, "pid": (info or {}).get("pid"),
                         "started": (info or {}).get("started")},
                "providers": self.providers(), "sessions": out, "max_tabs": MAX_TABS,
                "options": {"models": list(MODELS), "efforts": list(EFFORTS), "modes": list(MODES), "cwd": DEFAULT_CWD},
                "limits": self.limits(),
                "jarvis": {"paused": self.jarvis_paused(), "in_host": bool(j and j.get("alive")), "name": self.helper_name()}}

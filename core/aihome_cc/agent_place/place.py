"""Чи живуть агенти окремо від ядра і як ядро з ними працює (AH-321).

`current()` — None, коли агенти працюють тим самим користувачем (Windows, розробка): тоді діє звичайний код. На Linux
зі службою агентів — `Place`: запуск процесів і кілька прохань до помічника (helper.py).

Усі шляхи на боці агентів сталі й відомі ядру з установки. Від служби ядро бере лише «вдалось», «ні» або «так/ні»;
перевірка, на яку не відповіли, вважається непройденою.
"""
from __future__ import annotations
import base64
import json
import os
import sys
import threading
import time

from .launch import AgentLauncher, AgentsDown, RemoteProcess

SOCKET_ENV, HOME_ENV = "MOZOK_AGENT_SOCKET", "MOZOK_AGENT_HOME"
ANSWER = 20.0                        # с на одне прохання до помічника
FRESH = 30.0                         # с, доки віримо, що claude і codex стоять, де стояли


def separate() -> bool:
    """Агенти мають власного користувача: сам `claude` чи `codex` ядро тоді не запускає ніколи."""
    return bool(os.environ.get(SOCKET_ENV))


def refusal(owner_checked: bool) -> str:
    """Чому агентів тут не можна запускати; порожньо — можна.

    На Linux — лише окремим користувачем і лише коли ядро перевіряє власника: інакше токен із файлу сам дає всі права."""
    if os.name == "nt" or os.environ.get("MOZOK_AGENTS_SAME_USER") == "1":      # друге — розробка й тести
        return ""
    if not separate():
        return "На Linux агенти працюють лише окремою службою mozok-agent, а її тут немає."
    return "" if owner_checked else "Ядро ще не має перевірки власника, тож агентів не запускає."


def work_folder() -> str:
    """Типова робоча тека агентів, коли вони живуть окремо; інакше порожньо."""
    return os.environ.get(HOME_ENV, "/var/lib/mozok-agent") + "/work" if separate() else ""


class PlaceError(OSError):
    """Помічник служби агентів відмовив."""


class Place:
    def __init__(self, log, socket_path: str = "", home: str = "", python: str = sys.executable):
        self.log, self.launcher = log, AgentLauncher(socket_path or os.environ[SOCKET_ENV])
        self.home = home or os.environ.get(HOME_ENV) or "/var/lib/mozok-agent"
        self.state, self.work = self.home + "/mozok/state", self.home + "/work"
        self._python, self._lock, self._helper = python, threading.Lock(), None
        self._answers = None
        self._seen: tuple[float, dict] = (-1e9, {})
        self._kit: dict | None = None
        self._token = ""

    @property
    def host_socket(self) -> str:
        """Канал до хоста терміналів — поруч із каналом запуску."""
        return os.path.join(os.path.dirname(self.launcher.path), "host.sock")

    # ---- шляхи на боці агентів ----
    def terminal_file(self, name: str) -> str:
        return f"{self.state}/agents/{name}"

    def chat_file(self, name: str) -> str:
        return f"{self.state}/agent_chats/{name}"

    @property
    def token_file(self) -> str:
        return f"{self.state}/agent_token"

    @property
    def kit_folder(self) -> str:
        return f"{self.state}/agent_kit/mozok"

    def undo_folder(self, chat: str) -> str:
        from .. import agent_guard
        return f"{self.state}/{agent_guard.UNDO_DIR}/{chat}"

    # ---- процеси ----
    def spawn(self, argv: list[str], cwd: str = "") -> RemoteProcess:
        """Як ChatRegistry._spawn. claude і codex за назвою шукає служба: шлях до них ядру не потрібен."""
        return self.launcher.popen(argv, cwd, {"PYTHONIOENCODING": "utf-8"})

    def run(self, argv: list[str], data: str, timeout: float, cwd: str = "/") -> tuple[int, str, str]:
        return self.launcher.run(argv, data, timeout, cwd, {"PYTHONIOENCODING": "utf-8"})

    def claude(self) -> str | None:
        return "claude" if self._programs().get("claude") is True else None

    def codex(self) -> str | None:
        return "codex" if self._programs().get("codex") is True else None

    def _programs(self) -> dict:
        at, got = self._seen
        if time.monotonic() - at > FRESH:
            try:
                got = self.ask("programs")
            except OSError as e:
                self.log.warning("служба агентів: %s", e)
                got = {}
            got = got if isinstance(got, dict) else {}
            # нічого не знайшли чи служба мовчить — питаємо частіше, але не щоразу: сторінка не має чекати на мертву службу
            self._seen = (time.monotonic() - (0 if got.get("claude") else FRESH - 5), got)
        return got

    # ---- прохання до помічника ----
    def ask(self, do: str, **args):
        """Одне прохання. OSError — служби немає або вона відмовила."""
        line = json.dumps({"do": do, **args}, ensure_ascii=False)
        with self._lock:
            for again in (False, True):
                fresh = self._helper is None or self._helper.poll() is not None
                if fresh:
                    self._helper = self.launcher.popen([self._python, "-X", "utf8", "-m", "aihome_cc.agent_place.helper"], str(_code()), {"PYTHONIOENCODING": "utf-8"})
                    self._answers = iter(self._helper.stdout)
                    threading.Thread(target=lambda p: [None for _ in p.stderr], args=(self._helper,), daemon=True).start()
                p, stopper = self._helper, None
                try:
                    stopper = threading.Timer(ANSWER, p.kill)      # не відповів — зупинити: читання тоді закінчиться
                    stopper.start()
                    p.stdin.write(line + "\n")
                    p.stdin.flush()
                    got = json.loads(next(self._answers))
                    break
                except (OSError, ValueError, StopIteration) as e:
                    p.close()
                    self._helper = None
                    if fresh or again:        # щойно запущений не відповів: справа не в ньому
                        raise AgentsDown("Служба агентів не відповідає.") from e
                finally:
                    if stopper is not None:
                        stopper.cancel()
        if not isinstance(got, dict) or "ok" not in got:
            raise PlaceError(str(got.get("error") if isinstance(got, dict) else "")[:300] or "Служба агентів відмовила.")
        return got["ok"]

    def yes(self, do: str, **args) -> bool:
        """Питання «так чи ні»: без відповіді — ні."""
        try:
            return self.ask(do, **args) is True
        except OSError as e:
            self.log.warning("служба агентів, %s: %s", do, e)
            return False

    def folder(self, path: str) -> bool:
        return self.yes("folder", path=path)

    def inside(self, path: str, root: str) -> bool:
        return self.yes("inside", path=path, root=root)

    def refusal(self, tool: str, data, root: str) -> str:
        try:
            got = self.ask("refusal", tool=tool, data=data, root=root)
        except OSError:
            got = None
        return got if isinstance(got, str) else "Mozok: перевірити цю правку не вдалося, тож її не виконано."

    # ---- файли розмови ----
    def private_file(self, name: str, text: str) -> str:
        self.ask("private", name=name, text=text)
        return self.chat_file(name)

    def guard_file(self, chat: str, errand_root: str | None, role: str) -> str:
        self.ask("guard", chat=chat, errand_root=errand_root or "", role=role)
        return self.chat_file(f"guard.{chat}" + (".errand" if errand_root else "") + ".settings.json")

    def attach(self, chat: str, name: str, raw: bytes) -> str:
        self.ask("attach", chat=chat, name=name, data=base64.b64encode(raw).decode("ascii"))
        return f"{self.state}/agent_chat_files/{chat}/{name}"

    def drop(self, chat: str) -> None:
        try:
            self.ask("drop", chat=chat)
        except OSError as e:
            self.log.warning("служба агентів: файли закритої розмови лишились: %s", e)

    def ready(self, token: str, kit: dict[str, bytes] | None = None) -> None:
        """Перед запуском агента: його токен і скіли Mozok на місці. Незмінене вдруге не шлеться, доки живий помічник."""
        alive = self._helper is not None and self._helper.poll() is None
        if not alive or token != self._token:
            self.ask("token", text=token)
            self._token = token
        if kit is not None and (not alive or kit != self._kit):
            self.ask("kit", files={k: base64.b64encode(v).decode("ascii") for k, v in kit.items()})
            self._kit = dict(kit)


def _code():
    from .. import paths
    return paths.CODE


def current(log) -> Place | None:
    return Place(log) if separate() else None

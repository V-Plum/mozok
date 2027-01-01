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
import secrets
import subprocess
import sys
import threading
import time

from .. import safe_json
from .launch import AgentLauncher, AgentsDown, RemoteProcess

SOCKET_ENV, HOME_ENV = "MOZOK_AGENT_SOCKET", "MOZOK_AGENT_HOME"
ANSWER = 15.0                        # с на одне прохання до помічника, разом із чергою
DOWN = 5.0                           # с після мовчання, коли не питаємо знову
ONCE = 3                             # разових прохань водночас
FRESH = 5.0                          # с, доки віримо, що claude і codex стоять, де стояли
SILENT = "Служба агентів не відповідає."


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


def _words(v) -> str:
    """Чужий текст помилки для показу: коротко й без керівних знаків."""
    return "".join(ch for ch in v[:300] if ch.isprintable()) if isinstance(v, str) else ""


def known(said) -> str:
    """Пояснення, яке дав той бік: своїми словами Mozok каже лише те, що справді вміє сказати."""
    from .. import i18n
    return said if isinstance(said, str) and said in i18n.EN else ""


def quoted(said) -> str:
    """Те саме, але чужі слова теж показуємо — як чужі."""
    w = _words(said)
    return known(said) or (f"Агенти відповіли: «{w}»" if w else "Служба агентів відповіла не те.")


class Recent:
    """Останнє відоме від служби — для сторінок. Сторінка не чекає на той бік: бере, що є, а оновлює окремий потік.
    Лише перший, хто спитав, коли ще не відомо нічого, чекає FIRST секунд."""
    FIRST = 3.0

    def __init__(self, ask, fresh: float, log):
        self._ask, self._fresh, self._log = ask, fresh, log
        self._lock, self._known = threading.Lock(), threading.Event()
        self._at, self._busy, self._got = -1e9, False, None

    def get(self):
        with self._lock:
            start = not self._busy and time.monotonic() - self._at > self._fresh
            self._busy = self._busy or start
        if start:
            threading.Thread(target=self._refresh, daemon=True, name="agent-place-look").start()
        self._known.wait(self.FIRST)
        return self._got

    def now(self):
        """Для рішень, а не для сторінок: спитати зараз. OSError — відповіді немає."""
        self._got = self._ask()
        with self._lock:
            self._at = time.monotonic()
        self._known.set()
        return self._got

    def _refresh(self) -> None:
        try:
            self._got = self._ask()
        except Exception as e:                # noqa: BLE001 — чого не знаємо, того немає
            self._got = None
            self._log.info("служба агентів: %s", e)
        finally:
            with self._lock:
                self._at, self._busy = time.monotonic(), False
            self._known.set()


class PlaceError(OSError):
    """Помічник служби агентів відмовив."""


class CutShort(AgentsDown):
    """Прохання почалось, а кінця не видно: що з нього встигло статись — невідомо."""


class Place:
    patience: float | None = None    # с на прохання; None — ANSWER
    silence = DOWN

    def __init__(self, log, socket_path: str = "", home: str = "", python: str = sys.executable):
        self._slots = {False: threading.BoundedSemaphore(ONCE), True: threading.BoundedSemaphore(ONCE)}
        self._aside, self._lock_aside = None, threading.Lock()
        self.log, self.launcher = log, AgentLauncher(socket_path or os.environ[SOCKET_ENV])
        self.home = home or os.environ.get(HOME_ENV) or "/var/lib/mozok-agent"
        self.state, self.work = self.home + "/mozok/state", self.home + "/work"
        self._python, self._lock, self._helper = python, threading.Lock(), None
        self._down_until = -1e9
        self._seen = Recent(lambda: self.ask("programs"), FRESH, log)
        self._kit: dict | None = None
        self._token = ""

    @property
    def aside(self) -> Place:
        """Другий помічник, для показу (номери рядків): файл, що не читається, не має зупинити перевірок запобіжника."""
        with self._lock_aside:
            if self._aside is None:
                self._aside = Place(self.log, self.launcher.path, self.home, self._python)
                self._aside.launcher, self._aside.patience, self._aside.silence = self.launcher, 4.0, 30.0
            return self._aside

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
        return self._start(argv, cwd)

    def _start(self, argv: list[str], cwd: str, timeout: float | None = None) -> RemoteProcess:
        self._up()
        try:
            return self.launcher.popen(argv, cwd, {"PYTHONIOENCODING": "utf-8"}, timeout)
        except AgentsDown:
            self._down_until = time.monotonic() + DOWN
            raise

    def run(self, argv: list[str], data: str, timeout: float, cwd: str = "/") -> tuple[int, str, str]:
        p = self._start(argv, cwd)
        try:
            out, err = p.communicate(data, timeout)
        finally:
            p.abandon()
        return p.returncode, out, err

    def claude(self) -> str | None:
        return "claude" if self._programs().get("claude") is True else None

    def codex(self) -> str | None:
        return "codex" if self._programs().get("codex") is True else None

    def look(self) -> None:
        """Перед запуском: де claude і codex насправді. OSError — служба не відповіла (це не «не встановлено»)."""
        self._seen.now()

    def _programs(self) -> dict:
        got = self._seen.get()
        return got if isinstance(got, dict) else {}

    # ---- прохання до помічника ----
    def ask(self, do: str, **args):
        """Одне прохання. OSError — служби немає або вона відмовила. Довше за ANSWER не чекає ніхто, хоч би скільки їх
        стояло в черзі; після мовчання ще DOWN секунд усім відповідаємо «ні» одразу."""
        wait = self.patience or ANSWER
        until = time.monotonic() + wait
        self._up()
        if not self._lock.acquire(timeout=wait):
            raise AgentsDown(SILENT)
        try:
            self._up()                       # поки чекали, службу вже могли визнати мертвою
            got = self._exchange(do, args, until)
        except AgentsDown:
            self._down_until = time.monotonic() + self.silence
            raise
        finally:
            self._lock.release()
        if "ok" not in got:
            raise PlaceError(quoted(got.get("error")))
        return got["ok"]

    def once(self, do: str, timeout: float, **args):
        """Прохання, що може тривати або щось змінює: окремим процесом, повз чергу, і ніколи не повторюється саме. OSError — як у ask;
        CutShort — почалось і обірвалось."""
        mark = secrets.token_hex(8)
        slots = self._slots[do == "mcp"]             # місця в службі спільні з розмовами; сервери MCP відповідають хвилинами, тож решту не займають
        if not slots.acquire(timeout=ANSWER):
            raise AgentsDown("Служба агентів зайнята. Спробуйте ще раз за хвилину.")
        try:
            _, out, _ = self.run([self._python, "-X", "utf8", "-m", "aihome_cc.agent_place.helper", "--once"], json.dumps({"do": do, "id": mark, **args}) + "\n", timeout, str(_code()))
            got = safe_json.loads(out)
        except (subprocess.TimeoutExpired, ValueError) as e:
            raise CutShort(SILENT) from e
        finally:
            slots.release()
        if not isinstance(got, dict) or got.get("id") != mark:
            raise CutShort(SILENT)
        if "ok" not in got:
            raise PlaceError(quoted(got.get("error")))
        return got["ok"]

    def _up(self) -> None:
        if time.monotonic() < self._down_until:
            raise AgentsDown(SILENT)

    def _exchange(self, do: str, args: dict, until: float) -> dict:
        for again in (False, True):
            fresh = self._helper is None or self._helper.poll() is not None
            if fresh:
                self._helper = None
                self._helper = self._start([self._python, "-X", "utf8", "-m", "aihome_cc.agent_place.helper"], str(_code()), max(0.1, until - time.monotonic()))
                threading.Thread(target=lambda p: [None for _ in p.stderr], args=(self._helper,), daemon=True).start()
            p, mark = self._helper, secrets.token_hex(8)
            stopper = threading.Timer(max(0.1, until - time.monotonic()), p.abandon)      # не відповів — читання тоді закінчиться
            stopper.daemon = True
            stopper.start()
            try:
                p.stdin.write(json.dumps({"do": do, "id": mark, **args}) + "\n", until - time.monotonic())
                got = safe_json.loads(next(p.stdout))
                if not isinstance(got, dict) or got.get("id") != mark:      # відповідь на щось інше: далі вони йшли б зі зсувом
                    raise ValueError("не та відповідь")
                return got
            except Exception as e:           # noqa: BLE001 — що б звідти не прийшло, для нас це мовчання
                p.kill()
                self._helper = None
                if fresh or again or time.monotonic() >= until:      # щойно запущений не відповів: справа не в ньому
                    raise AgentsDown(SILENT) from e
            finally:
                stopper.cancel()
        raise AgentsDown(SILENT)

    def yes(self, do: str, **args) -> bool:
        """Питання «так чи ні»: без відповіді — ні."""
        try:
            return self.ask(do, **args) is True
        except OSError as e:
            self.log.warning("служба агентів, %s: %s", do, e)
            return False

    def folder(self, path: str) -> bool:
        return self.yes("folder", path=path)

    def voice_folder(self) -> str:
        """Порожня робоча тека розмов голосу (voice_ask.py) на боці агентів."""
        self.ask("voice")
        return f"{self.state}/voice_ask"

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

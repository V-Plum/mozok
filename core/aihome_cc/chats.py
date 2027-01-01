"""Mozok: розмови з агентом у власній оболонці замість термінала (AH-174).

Кожна розмова — це офіційний Claude Code у режимі потоку (`claude -p --input-format stream-json --output-format
stream-json`) під підпискою власника: ні ключів API, ні власного входу. Ядро лише запускає CLI, пише йому повідомлення
в stdin і розбирає рядки JSON зі stdout у прості події для інтерфейсу.

- id розмови = id сесії Claude (`--session-id` першого разу, далі `--resume`): після перезапуску ядра чи комп'ютера
  розмова триває з того ж місця. Процес живе, поки розмовою користуються; впав чи зупинений — підніметься на
  наступному повідомленні.
- Події для показу (текст, виклики інструментів зі скороченими даними, запити дозволів, підсумок ходу) ядро веде
  саме, у `state/agent_chats/<id>.jsonl`: транскрипти Claude воно не читає.
- Дозволи: CLI питає через `chat_perm.py` (MCP на stdio) → ядро показує картку → власник відповідає у вікні.
- Перервати хід — зупинити процес (задокументованого повідомлення «перервати» для сторонніх програм немає);
  сесія лишається, наступне повідомлення її відновлює.
"""
from __future__ import annotations

import json
import os
import pathlib
import secrets
import subprocess
import sys
import threading
import time
import uuid

from . import agent_roles, chat_rules, codex_roles, paths
from .chat_seal import ChatSeal
from .agents import DEFAULT_CWD, EFFORTS, MODELS, MODES, AgentError, _claude_exe, _pick
from . import agent_guard
from .agents import guard_selftest as _guard_selftest, guard_settings as _guard_settings
from .chat_ask import ChatAsk
from .chat_base import (BRANCH_CHARS, BRANCH_CLOSE, BRANCH_OPEN, BUDGET, ChatError, IMAGE_EXT, KEEP_EVENTS, MAX_PLAN, QUESTION_TOOL,
                        ROLE_MODES, TEXT_CAP, _count, brief, budget_of, inside, limit_info, result_text, rule_minutes)
from .chat_process import ChatProcess
from .chat_send import ChatSend
from .chat_stream import ChatStream
from .os_process import NO_WINDOW

STATE = paths.STATE
MAX_CHATS = 12

BUDGET_TICK = 10.0            # як часто фоновий потік звіряє бюджети зайнятих розмов, с

IDLE_STOP_SEC = 6 * 3600      # процес без руху довше — зупинити (сесія лишається)
MAX_CHAT_BYTES = 200 * 2 ** 20  # стеля вкладень на одну розмову (AH-176): тека не росте без меж
ROLE_MODE = "Розмова з роллю працює лише в режимах «питати дозволу» й «план»."


class Chat(ChatProcess, ChatStream, ChatSend, ChatAsk):
    """Одна розмова: налаштування, події, процес CLI. Тут — Claude Code; Codex (AH-237) — підклас у chat_codex.py, що
    міняє лише мову спілкування з процесом: стрічка, дозволи, черга, бюджет і скасування правок спільні."""
    PROVIDER, CLI = "claude", "Claude Code"

    def __init__(self, reg: "ChatRegistry", meta: dict):
        self.reg, self.meta = reg, meta
        self.lock = threading.Condition()
        self.events: list[dict] = []
        self.seq = 0
        self.rev = 0                      # зростає на будь-яку зміну (подія, частковий текст, стан) — для довгого опитування
        self.partial = ""
        self.busy = False
        self.owed: list[tuple[int, bool]] = []  # надіслані повідомлення, яких CLI ще не взяв: (seq події, чи з черги)
        self.replays = False              # цей процес CLI підтверджує взяті повідомлення (--replay-user-messages)
        self.phase: dict = {}             # що агент робить просто зараз: what, since, name, tokens
        self.turn_since = 0.0
        self.steps = 0                    # викликів інструментів за поточний хід, разом із субагентами (AH-239)
        self.turn = 0                     # номер ходу: рішення про зупинку стосується лише того ходу, де його ухвалено
        self.waited = 0.0                 # скільки цього ходу агент чекав на власника: у бюджет часу не йде
        self.snapping = False             # знімок стану дому саме збирається чи їде з першим повідомленням (AH-229)
        self.stdin_lock = threading.Lock()      # у stdin CLI пишуть і надсилання, і переривання — по одному рядку
        self.over: dict | None = None     # яку межу бюджету перевищено: хід зупиняється, підсумок це назве
        self.undoing = False              # саме скасовуються правки файлів: новий хід зачекає (AH-225)
        self.halting = None               # процес, якому надіслано прохання перервати хід (чекаємо на підсумок)
        self.pending: dict[str, dict] = {}      # req → {event, allow, message, done}
        self.proc: subprocess.Popen | None = None
        self.asking = 0
        self.key = ""
        self.errand_run = False
        self.last_io = 0.0
        self.info: dict = {}              # із system/init і підсумків: модель, контекст, ліміти
        for k, low in (("context_window", 1000), ("context_tokens", 1)):    # кільце контексту є й одразу після перезапуску ядра
            v = _count(meta.get(k), low, 10_000_000)
            if v is not None:
                self.info[k] = v
        self._load()

    # ---- події ----
    @property
    def file(self) -> pathlib.Path:
        return self.reg.dir / f"{self.meta['id']}.jsonl"

    def _load(self):
        try:
            lines = self.file.read_text(encoding="utf-8").splitlines()[-KEEP_EVENTS:]
        except OSError:
            return
        for ln in lines:
            try:
                self.events.append(json.loads(ln))
            except ValueError:
                continue
        self.seq = max((e.get("seq") or 0 for e in self.events), default=0)
        for e in self.events:             # запит дозволу без відповіді з минулого запуску вже ніхто не чекає
            if e["kind"] == "ask" and not any(a["kind"] == "answer" and a.get("req") == e.get("req") for a in self.events):
                e["stale"] = True
        self.meta.setdefault("seen", self.seq)   # розмови, що були до вхідної скриньки (AH-209), не стають «непрочитаними»

    def emit(self, kind: str, **data) -> dict:
        with self.lock:
            self.seq += 1
            ev = {"seq": self.seq, "t": round(self.reg.now(), 1), "kind": kind, **data}
            self.events.append(ev)
            del self.events[:-KEEP_EVENTS]
            self.rev += 1
            self.lock.notify_all()
            try:                          # під замком: у файлі події йдуть у тому ж порядку, що й номери
                with self.file.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
            except (OSError, ValueError) as e:
                self.reg.log.debug("розмова %s: подію не записано: %s", self.meta["id"], e)
        return ev

    def touch(self):
        with self.lock:
            self.rev += 1
            self.lock.notify_all()


    # ---- вхідна скринька (AH-209) ----
    def mark_seen(self, seq: int) -> bool:
        """Власник побачив стрічку до цієї події: завершені ходи до неї більше не «непрочитані»."""
        with self.lock:
            seq = min(int(seq), self.seq)
            if seq <= (self.meta.get("seen") or 0):
                return False
            self.meta["seen"] = seq
            self.rev += 1
            self.lock.notify_all()
        self.reg.save()
        return True

    def _unread(self) -> dict | None:
        """Останній підсумок ходу, якого власник ще не бачив (викликати під замком). Зупинений власником — не новина."""
        if self.busy:
            return None
        seen = self.meta.get("seen") or 0
        for e in reversed(self.events):
            if e["seq"] <= seen:
                return None
            if e["kind"] in ("result", "error"):
                break
        else:
            return None
        # Зупинка за бюджетом — новина, навіть коли після неї вже пройшов наступний хід із черги: власник її не просив.
        over = next((x for x in reversed(self.events) if x["seq"] > seen and x["kind"] == "result" and x.get("budget")), None)
        if over is not None:
            return over
        return None if e["kind"] == "result" and e.get("stopped") else e

    def inbox(self) -> list[dict]:
        """Що в цій розмові чекає на людину: запити дозволу й завершений хід, якого вона ще не бачила."""
        cid, title = self.meta["id"], self.meta["title"]
        with self.lock:
            out = [{"id": f"ask:{cid}:{p['req']}", "kind": "ask", "chat": cid, "req": p["req"], "title": title,
                    "tool": p.get("tool") or "", "input": p.get("input"), "since": p.get("t"),
                    **({"question": True} if p.get("question") else {}), **({"once": True} if p.get("once") else {}), **({"cut": True} if p.get("cut") else {}), **({"diff": p["diff"]} if p.get("diff") else {}),
                    **({"plan": True, "text": p.get("plan_text") or ""} if p.get("plan") else {}), **({"opinion": p["opinion"]} if p.get("opinion") else {})}
                   for p in self.pending.values() if not p["done"]]
            res = self._unread()
            if res is not None:
                said = next((e.get("text", "") for e in reversed(self.events)
                             if e["seq"] < res["seq"] and e["kind"] == "text" and not e.get("parent")), "")
                bad = res["kind"] == "error" or not res.get("ok")
                out.append({"id": f"done:{cid}:{res['seq']}", "kind": "failed" if bad else "done", "chat": cid, "seq": res["seq"],
                            "title": title, "text": (res.get("text") if bad and res.get("text") else said)[:240], "since": res["t"],
                            **({"budget": res["budget"]} if res.get("budget") else {})})
        return out

    def public(self) -> dict:
        limit = (self.meta.get("budget") or {}).get("limit")
        blind = bool(limit) and not self._limit_seen()[1]       # читає файл — до замка
        with self.lock:
            return {**{k: self.meta.get(k) for k in ("id", "title", "cwd", "model", "effort", "mode", "created", "last")}, "provider": self.PROVIDER,
                    "alive": self.alive(), "busy": self.busy, "allow": list(self.meta.get("allow") or []),
                    "allow_until": self._temp(), "budget": dict(self.meta.get("budget") or {}), "role": agent_roles.role_of(self.meta),
                    **({"budget_blind": True} if blind else {}), **({"unsure": True} if self.meta.get("unsure") else {}),
                    "unread": self._unread() is not None,
                    "files_bytes": self.files_bytes() if self.files_dir.exists() else 0,
                    "waiting": sum(1 for p in self.pending.values() if not p["done"])}

    def view(self, after: int = 0) -> dict:
        with self.lock:
            return {"chat": self.public(), "rev": self.rev, "partial": self.partial, "info": dict(self.info),
                    "phase": dict(self.phase) if self.busy else {}, "turn_since": self.turn_since if self.busy else 0,
                    "now": round(self.reg.now(), 1),
                    "events": [e for e in self.events if e["seq"] > after],
                    "pending": [p["req"] for p in self.pending.values() if not p["done"]],
                    "opinions": {p["req"]: p["opinion"] for p in self.pending.values() if not p["done"] and p.get("opinion")}}      # AH-328

    def wait(self, after: int, rev: int, timeout: float) -> dict:
        end = time.monotonic() + timeout
        with self.lock:
            while self.rev == rev and time.monotonic() < end:
                self.lock.wait(timeout=max(0.05, end - time.monotonic()))
        return self.view(after)


class ChatRegistry:
    def __init__(self, log, core_url: str = "http://127.0.0.1:8787", state: pathlib.Path = STATE, exe=_claude_exe,
                 spawn=None, now=time.time, ask_wait: float = 3600.0, reaper: bool = True, codex=None, place=None, seal=None):
        self.place = place                               # AH-321: служба агентів, коли вони живуть під власним користувачем; None — разом з ядром
        self.codex = codex                               # AH-237: CodexCli — де codex, які моделі й ліміти; None — розмов із Codex немає
        self.choice = None                               # AH-345: agent_choice.Choice — з ким розмова, коли агента не названо; ставить ядро
        self.kit = None                                  # AH-184: скіли й сервер MCP; ставить ядро
        self.perms = ChatSeal(log, seal)                 # AH-326: печатка на дозволах розмов
        self.on_ask = None                               # AH-305: з'явився запит дозволу чи питання
        self.on_rule = None                              # AH-295: доручення запам'ятовує сталий дозвіл; ставить ядро
        self.log, self.core_url, self.exe, self.now, self.ask_wait = log, core_url, exe if place is None else place.claude, now, ask_wait
        self.file, self.dir = state / "agent_chats.json", state / "agent_chats"
        self.files_root = state / "agent_chat_files"   # окрема тека: її одним шляхом виключено з бекапів (AH-176)
        self.undo_root = state / agent_guard.UNDO_DIR   # копії файлів перед правками (AH-225); уся тека агентам закрита
        self.state = state
        self.snapshot_fn = None                          # знімок стану дому для першого повідомлення (ставить ядро; AH-229)
        self.limits_fn = None                            # звідки брати ліміти підписки (ставить ядро)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.spawn = spawn or (self._spawn if place is None else self._spawn_apart)
        self.rate_limit = None
        self._lock = threading.Lock()
        self.chats: dict[str, Chat] = {}
        self.asking = 0                      # запитів дозволу, що саме чекають (AH-321)
        try:
            stored = json.loads(self._stored())
            self.perms.loaded(stored)                    # до narrow: звіряється саме те, що у файлі
            for meta in stored:
                if meta.get("allow"):
                    meta["allow"] = chat_rules.narrow(meta["allow"])
                self.chats[meta["id"]] = self._kind(meta.get("provider"))(self, meta)
            if self.perms.dropped:                       # щоб наступний старт не казав про те саме
                self.save()
        except FileNotFoundError:
            self.perms.loaded([])                        # файла ще немає: підкладений до першого запису теж буде видно
        except (OSError, ValueError, KeyError, TypeError):
            pass
        if reaper:
            threading.Thread(target=self._guard_check, daemon=True, name="chat-guard-check").start()
            threading.Thread(target=self._reap, daemon=True, name="chat-reaper").start()
            threading.Thread(target=self._watch, daemon=True, name="chat-budget").start()

    @staticmethod
    def _kind(provider):
        if provider == "codex":
            from .chat_codex import CodexChat
            return CodexChat
        return Chat

    def _offer(self, provider: str, model: str = "") -> tuple[tuple, tuple]:
        """Моделі й зусилля, з яких можна вибирати для цього провайдера; зусилля — названої моделі."""
        return (self.codex.models(), self.codex.efforts(model)) if provider == "codex" and self.codex is not None else (MODELS, EFFORTS)

    def _guard_check(self) -> None:
        try:
            problem = _guard_selftest() if self.place is None else self.place.ask("guard_works")
        except OSError as e:
            problem = str(e)
        if problem:
            self.log.warning("запобіжник ключів для агентів не працює (%s): %s", problem, "сесії йдуть без нього" if self.place is None else "сесії не стартують")

    def rule_changed(self, chat, tool: str, on: bool, by: str = "ui") -> None:
        if self.on_rule is not None:
            try:
                self.on_rule(chat, tool, on, by)
            except Exception as e:       # noqa: BLE001 — дозвіл у розмові вже діє; не запам'яталось у дорученні — наступний запуск спитає
                self.log.warning("розмови: дозвіл %s не записався в доручення: %r", tool, e)

    def guard_settings(self, errand_root: str | None = None, chat_id: str = "", role: str = "") -> str:
        """Файл налаштувань із запобіжником (ключі Mozok агентові недоступні) — для кожного запуску розмови.
        chat_id — розмова зі своєю текою копій перед правками (AH-225)."""
        if self.place is not None:
            return self.place.guard_file(chat_id, errand_root, role)
        return _guard_settings(self.dir, errand_root, str(self.undo_root / chat_id) if chat_id else None, chat_id, **({"role": role} if role else {}))

    def branch(self, cid: str, seq) -> Chat:
        """Гілка розмови від повідомлення seq (AH-225): нова розмова з тими самими налаштуваннями, яка з першим
        повідомленням отримає переказ попередньої до цього місця. Сесію CLI не копіюємо: офіційного способу
        відгалузити її від середини немає, тож гілка чесно починає з переказу, а не з повної пам'яті."""
        src = self.get(cid)
        src._known_role()                    # гілка бере роль звідси: непідтверджену — ні (AH-326)
        text = src.digest(seq)
        m = src.meta
        chat = self.create("Гілка: " + m["title"], m.get("cwd") or "", m.get("model") or "", m.get("effort") or "", m.get("mode") or "", m.get("budget"), provider=src.PROVIDER, role=agent_roles.role_of(m))
        chat.meta["preface"] = text
        chat.meta["branch_of"] = {"id": m["id"], "title": m["title"], "seq": seq}
        chat.emit("branch", title=m["title"], of=seq)
        self.save()
        return chat

    @staticmethod
    def _spawn(argv: list[str], cwd: str) -> subprocess.Popen:
        from .codex_cli import clean_env
        env = clean_env() if "app-server" in argv[1:2] else dict(os.environ, PYTHONIOENCODING="utf-8")   # Codex — без ключів API з оточення
        return subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                encoding="utf-8", errors="replace", bufsize=1, creationflags=NO_WINDOW)

    def _spawn_apart(self, argv: list[str], cwd: str):
        """Те саме в службі агентів: спершу їхній токен і скіли."""
        if self.kit is not None:
            self.kit.make_ready()
        return self.place.spawn(argv, cwd)

    def look(self) -> None:
        """Перед рішенням «запускати чи ні»: сторінкам вистачає недавнього стану служби агентів, а тут потрібен теперішній."""
        if self.place is not None:
            try:
                self.place.look()
            except OSError as e:
                raise ChatError(str(e)) from e
            if self.codex is not None:
                self.codex.forget()

    def is_folder(self, path: str) -> bool:
        """Чи є така тека для агента. Коли він живе окремо, ядро в його теки не заглядає — питає службу."""
        return os.path.isdir(path) if self.place is None else self.place.folder(path)

    @property
    def agent_state(self) -> str:
        """Тека стану Mozok на боці агентів: її шлях знають хуки їхніх сесій."""
        return str(paths.STATE) if self.place is None else self.place.state

    def _reap(self):
        while True:
            time.sleep(300)
            for c in list(self.chats.values()):
                if c.alive() and not c.busy and self.now() - c.last_io > IDLE_STOP_SEC:
                    c.stop()

    def _watch(self):
        """Бюджет часу й ліміту має спрацювати й тоді, коли агент довго мовчить в одному кроці."""
        while True:
            time.sleep(BUDGET_TICK)
            for c in list(self.chats.values()):
                try:
                    if c.busy and c.meta.get("budget"):
                        c.check_budget()
                except Exception as e:       # noqa: BLE001 — одна розмова не має зупинити нагляд за рештою
                    self.log.warning("бюджет розмови %s: %s", c.meta.get("id"), e)

    def _stored(self) -> str:
        """Зайнятий на мить файл (антивірус, копія) — не порожній список: інакше наступний запис стер би всі розмови."""
        for left in (4, 3, 2, 1, 0):
            try:
                return self.file.read_text(encoding="utf-8")
            except FileNotFoundError:
                raise
            except OSError:
                if not left:
                    raise
                time.sleep(0.2)
        return "[]"

    def save(self):
        with self._lock, self.perms.lock:
            self.verify_rules()
            metas = [c.meta for c in list(self.chats.values())]
            self.perms.sign(metas)
            text = json.dumps(metas, ensure_ascii=False, indent=1)
            was = self.perms.saving(json.loads(text))    # запечатується рівно те, що піде у файл
            tmp = self.file.with_suffix(".tmp")
            try:
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(self.file)
            except BaseException:
                self.perms.back(was)
                raise
            self.perms.kept()

    def verify_rules(self) -> None:
        """Дозволи, яких на старті не було з чим звірити, — звірити раніше, ніж вони спрацюють."""
        self.perms.verify([c.meta for c in list(self.chats.values())])
        with self.perms.lock:
            hit, self.perms.stop = self.perms.stop, set()
        for cid in hit:                                  # процес, запущений із непідтвердженим режимом, із ним би й працював далі
            chat = self.chats.get(cid)
            if chat is not None and chat.alive():        # окремим потоком: тут можуть тримати замок реєстру
                threading.Thread(target=chat.stop, args=("Дозволи розмови не підтверджено, агента зупинено.",), daemon=True).start()

    def confirm_role(self, cid: str, role: str) -> bool:
        """Людина у вікні каже, що показана роль (або її відсутність) правильна: розмова знову запускається."""
        c = self.get(cid)
        self.verify_rules()
        with self.perms.lock:
            if not c.meta.get("unsure"):
                return False
            if role != agent_roles.role_of(c.meta):      # підтверджують саме те, що бачили
                raise ChatError("Роль розмови тим часом змінилась. Оновіть сторінку.")
            c._known_role(sure=True)
            c.meta.pop("unsure")
            self.perms.sign([x.meta for x in list(self.chats.values())])
            if self.perms.seal is not None and (self.perms.silent() or "sig" not in c.meta):
                c.meta["unsure"] = True
                raise ChatError("Сховище паролів зараз не відповідає, тож підтвердження не записати. Спробуйте трохи згодом.")
        self.save()
        c.touch()
        return True

    def perm_config(self, chat: Chat) -> pathlib.Path | str:
        """Файл `--mcp-config` для містка дозволів; ключ у ньому одноразовий, на час життя процесу."""
        p = self.dir / f"{chat.meta['id']}.mcp.json"
        errand = chat.errand_run or chat.meta.get("errand")
        if errand or agent_roles.role_of(chat.meta):   # Mozok для доручення й розмови з роллю — завжди наш місток, і він називає ядру цю розмову
            from . import skills
            b = skills.bridge(self.core_url, "Доручення" if errand else "Claude Code", self.place.token_file if self.place is not None else "")
            b["env"].update(MOZOK_CHAT=chat.meta["id"], MOZOK_CHAT_KEY=chat.key)
            extra = {"mozok": b}
        else:
            extra = self.kit.servers("Claude Code") if self.kit is not None else {}
        text = json.dumps({"mcpServers": {"mozok_ask": {
            "command": sys.executable.replace("pythonw.exe", "python.exe"),
            "args": [str(pathlib.Path(__file__).with_name("chat_perm.py"))],
            "env": {"MOZOK_CORE": self.core_url, "MOZOK_CHAT": chat.meta["id"], "MOZOK_CHAT_KEY": chat.key}},
            **extra}})
        return self.private_file(p.name, text)

    def role_changed(self, role: str) -> None:
        """Можливості власної ролі змінюють (AH-302): дозволи, дані їй у розмовах, знімаються."""
        hit = False
        for c in list(self.chats.values()):
            with self.perms.lock, c.lock:
                if c.meta.get("role") == role and (c.meta.get("allow") or c.meta.get("allow_until")):
                    c.meta["allow"], c.meta["allow_until"], hit = [], {}, True
        if hit:
            self.save()

    def private_file(self, name: str, text: str) -> pathlib.Path | str:
        """Файл для запуску CLI в теці, закритій від агентів."""
        if self.place is not None:
            return self.place.private_file(name, text)
        p = self.dir / name
        p.write_text(text, encoding="utf-8")
        return p

    def get(self, cid: str) -> Chat:
        c = self.chats.get(cid)
        if c is None:
            raise ChatError("Такої розмови немає.")
        return c

    def by_key(self, cid: str, key: str) -> Chat | None:
        c = self.chats.get(cid)
        return c if c is not None and c.key and key and secrets.compare_digest(c.key, key) else None

    def create(self, title: str = "", cwd: str = "", model: str = "", effort: str = "", mode: str = "", budget=None,
               snapshot: bool = False, about: str = "", spare: int = 0, provider: str = "", role: str = "") -> Chat:
        """about — про яку подію розмова (AH-212); spare — скільки місць лишити іншим (дорученням за розкладом)."""
        budget = budget_of(budget)
        if len(self.chats) >= MAX_CHATS - max(0, spare):
            raise ChatError(f"Розмов уже {MAX_CHATS}; закрийте зайву.")
        provider = provider or (self.choice.now(model) if self.choice is not None else "claude")
        if provider not in ("claude", "codex"):
            raise ChatError("Невідомий провайдер.")
        if not agent_roles.known(role):
            raise ChatError("Такої ролі немає.")
        if role and provider == "codex" and not codex_roles.known(role):
            raise ChatError("Цієї ролі розмова з Codex не має. Створіть нову розмову.")
        if role and (_pick(mode, MODES) or "manual") not in ROLE_MODES:
            raise ChatError(ROLE_MODE)
        self.look()
        if provider == "codex":
            if self.codex is None or not self.codex.exe():
                raise ChatError("Codex не знайдено на цьому комп'ютері.")
        elif not self.exe():
            raise ChatError("Claude Code не знайдено на цьому комп'ютері.")
        models, efforts = self._offer(provider, model)
        if provider == "codex" and (model or effort) and not models:       # ще не ввійшли: «невідома модель» нічого б не пояснила
            raise ChatError(self.codex.problem())
        cwd = (cwd or DEFAULT_CWD).strip()
        if not self.is_folder(cwd):
            raise ChatError(f"Теки {cwd} немає.")
        n = len(self.chats) + 1
        meta = {"id": str(uuid.uuid4()), "title": (title or "").strip()[:60] or f"Розмова {n}", "cwd": cwd,
                **({"provider": provider} if provider != "claude" else {}),
                "model": _pick(model, models), "effort": _pick(effort, efforts), "mode": _pick(mode, MODES) or "manual",
                "created": round(self.now()), "last": None, "started": False, **({"budget": budget} if budget else {}),
                **({"role": role} if role else {}),
                **({"snapshot": True} if snapshot is True and (not role or agent_roles.get(role)["snapshot"]) else {}), **({"about": about} if about else {})}
        chat = self._kind(provider)(self, meta)
        self.chats[meta["id"]] = chat
        self.save()
        return chat

    def set_options(self, cid: str, title=None, model=None, effort=None, mode=None, budget=None) -> list[str]:
        """Зміни діють із наступного ходу: процес перезапускається з новими прапорцями й тим самим id сесії.
        Назву й бюджет (AH-239) можна міняти будь-коли: бюджет діє одразу, і на хід, що вже триває."""
        c = self.get(cid)
        new_budget = budget_of(budget) if budget is not None else None
        if c.busy and any(v is not None for v in (model, effort, mode)):   # назву можна міняти будь-коли
            raise ChatError("Агент зараз працює; змініть після завершення ходу.")
        if mode is not None and agent_roles.role_of(c.meta):
            mode = _pick(mode, MODES) or "manual"
            if mode not in ROLE_MODES:
                raise ChatError(ROLE_MODE)
        changed = []
        if title is not None and title.strip() and title.strip()[:60] != c.meta["title"]:
            c.meta["title"] = title.strip()[:60]
            changed.append("title")
        models, efforts = self._offer(c.PROVIDER) if model is not None or effort is not None else ((), ())
        for key, val, allowed in (("model", model, models), ("effort", effort, efforts), ("mode", mode, MODES)):
            if val is not None and _pick(val, allowed) != (c.meta.get(key) or ""):
                c.meta[key] = _pick(val, allowed)
                changed.append(key)
        if new_budget is not None and new_budget != (c.meta.get("budget") or {}):
            with c.lock:
                c.meta["budget"] = new_budget
            changed.append("budget")
        if changed:
            self.save()
            if set(changed) - {"title", "budget"}:
                c.stop()
            c.touch()
        if "budget" in changed:
            c.check_budget()
        return changed

    def close(self, cid: str) -> str:
        c = self.get(cid)
        c.stop()
        del self.chats[cid]
        self.save()
        for p in (c.file, self.dir / f"{cid}.mcp.json", self.dir / f"{cid}.role.txt", self.dir / f"guard.{cid}.settings.json", self.dir / f"guard.{cid}.errand.settings.json"):   # події показу; сама сесія Claude лишається у його сховищі
            try:
                p.unlink()
            except OSError:
                pass
        if self.place is not None:
            self.place.drop(cid)
        import shutil
        shutil.rmtree(self.dir / cid, ignore_errors=True)    # вкладення цієї розмови (стара тека до AH-176)
        shutil.rmtree(self.files_root / cid, ignore_errors=True)
        shutil.rmtree(self.undo_root / cid, ignore_errors=True)   # копії перед правками: без розмови скасовувати нічого;
        # версії «до скасування» (undo_root/undone) лишаються: вони можуть бути єдиною копією чиєїсь роботи
        return c.meta["title"]

    def inbox(self) -> list[dict]:
        return [item for c in sorted(self.chats.values(), key=lambda c: c.meta["created"]) for item in c.inbox()]

    def describe(self) -> dict:
        return {"chats": [c.public() for c in sorted(self.chats.values(), key=lambda c: c.meta["created"])],
                "models": list(MODELS), "efforts": list(EFFORTS), "modes": list(MODES), "roles": agent_roles.describe(), "max": MAX_CHATS, "budget_max": dict(BUDGET),
                "available": bool(self.exe()), "default_cwd": DEFAULT_CWD, "rate_limit": self.rate_limit,
                "limits": self._limits(), "max_chat_bytes": MAX_CHAT_BYTES,
                **({"codex": self.codex.describe()} if self.codex is not None else {}), **({"choice": self.choice.describe()} if self.choice is not None else {})}

    def _limits(self):
        try:
            return self.limits_fn() if self.limits_fn else None
        except Exception:      # noqa: BLE001 — ліміти лише для показу
            return None

    def shutdown(self):
        for c in list(self.chats.values()):
            c.stop()

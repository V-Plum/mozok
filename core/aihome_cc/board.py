"""Дошка доручень (AH-234): черга задач для агентів — хто взяв, у якому стані, де розмова й що вийшло.

Замінює реєстр у файлі та листування сесій. Задачу ставить власник (вона одразу в черзі) або пропонує агент (вона чекає
на згоду власника: слова одного агента не є наказом для іншого). Узяти її може розмова Mozok чи будь-яка інша сесія
агента, під'єднана через MCP; власник може й сам дати задачу новій розмові.

Стани: proposed (пропозиція агента) → open (у черзі) → taken (роблять) ⇄ waiting (агент питає власника) → done | failed;
cancelled — власник зняв. Повернути в чергу можна будь-яку взяту чи закриту.

Чого дошка НЕ робить: не дає прав. Взята задача — це текст; кожна дія агента питає дозволу так само, як завжди.

Хто взяв — розмова Mozok (за її ключем, тож інша розмова за неї не відповість) або сесія ззовні: під'єднання й ім'я,
яким вона назвалась. Ім'я зовнішньої сесії перевірити нічим: воно від випадкового змішування, а не від обману.
"""
from __future__ import annotations
import contextlib
import json
import math
import pathlib
import re
import threading
import time

from . import paths
from .agents import AgentError
from .tg_approve import visible

_FILE = paths.STATE / "board.json"
STATES = ("proposed", "open", "taken", "waiting", "done", "failed", "cancelled")
ACTIVE = ("proposed", "open", "taken", "waiting")
HELD = ("taken", "waiting")
CLOSED = ("done", "failed", "cancelled")
MAX_ACTIVE = 100               # відкритих задач на дошці
MAX_FROM_AGENTS = 40           # з них поставлених агентами: решта місць — власникові
KEEP_CLOSED = 60               # стільки закритих лишається, старіші зникають
KEEP_AGENT_CLOSED = 20         # а тих, що агенти записали самі без згоди власника, — стільки: задач власника вони не витісняють
HOUR = 3600
ADDS_PER_HOUR = 30             # записів від усіх агентів за годину
ASKS_PER_HOUR = 30             # нових питань власникові за годину: кожне — сповіщення на телефон
ONE_PER_HOUR = 15              # з них від однієї розмови чи під'єднання: решту місць один агент не забирає
TASK_ASKS_PER_HOUR = 6         # з однієї задачі
DECLINED_FOR = 7 * 86400       # зняту власником задачу з тим самим посиланням агент не пропонує знову
MAX_NAME, MAX_BODY, MAX_SAID, MAX_LINK, MAX_WHO = 120, 4000, 2000, 300, 60
OWNER = "власник"
_SPOKEN = ("said", "answer", "out", "note")      # сказане під час попередньої роботи: новий виконавець починає з чистого
INTERRUPTED = "Mozok перезапустився, перш ніж агент узявся: задача знову в черзі."
_KEY = re.compile(r"[A-Z][A-Z0-9]{1,9}-\d{1,6}")      # ключ задачі в трекері: AH-234


class BoardError(AgentError):
    """Відмова з текстом для людини й агента."""


def _text(v, cap: int, what: str, need: bool = True) -> str:
    """Текст, що його покажуть людині: невидимі знаки стають видимими, щоб прочитане й виконане були тим самим."""
    if v is not None and not isinstance(v, str):
        raise BoardError(f"{what}: потрібен текст.")
    s = visible((v or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")).strip()
    if need and not s:
        raise BoardError(f"{what}: порожньо.")
    if len(s) > cap:
        raise BoardError(f"{what}: до {cap} символів.")
    return s


def _name(v, cap: int = MAX_NAME, what: str = "Назва задачі") -> str:
    return _text(" ".join(v.split()) if isinstance(v, str) else v, cap, what)


def _link(v) -> str:
    s = _text(v, MAX_LINK, "Посилання", need=False)
    if s and not _KEY.fullmatch(s) and not re.fullmatch(r"https?://[^\s\"'<>\\]+", s):
        raise BoardError("Посилання: адреса http(s) або ключ задачі, наприклад AH-234.")
    return s


def _same(a: dict | None, b: dict | None) -> bool:
    """Чи це той самий виконавець: розмова — за id, сесія ззовні — за під'єднанням та іменем."""
    if not a or not b:
        return False
    if a.get("chat") or b.get("chat"):
        return a.get("chat") == b.get("chat")
    return a.get("name") == b.get("name") and a.get("via") == b.get("via")


def _source(who: dict) -> str:
    """Звідки агент — для меж за годину: ім'я сесії ззовні тут не рахується, його можна міняти щоразу."""
    return who.get("chat") or "via:" + str(who.get("via"))


class Board:
    def __init__(self, facade, log, path: pathlib.Path = _FILE, now=time.time):
        self.facade, self.log, self.path, self._now = facade, log, path, now
        self._lock = threading.RLock()
        self._items: list[dict] = []
        self._next = 1
        self._adds: list[tuple[float, str]] = []           # коли й хто записував і питав: лише в пам'яті
        self._asks: list[tuple[float, str, int]] = []
        self._frozen = False                   # файл є, але не читається: нічого не записуємо поверх
        self._load()

    # ---- файл ----
    def _load(self) -> None:
        text = None
        for _ in range(3):
            try:
                text = self.path.read_text(encoding="utf-8")
                break
            except FileNotFoundError:
                return
            except (OSError, UnicodeDecodeError) as e:
                err = e
                time.sleep(0.2)
        if text is None:
            self._frozen = True
            self.log.warning("дошка: файл %s не читається (%s); до перезапуску ядра дошка не змінюється", self.path, err)
            return
        try:
            raw = json.loads(text)
            rows = raw["items"]
            if not isinstance(rows, list):
                raise TypeError("не перелік")
        except (ValueError, TypeError, KeyError) as e:
            self.log.warning("дошка: файл %s зіпсовано (%s); копію залишено поруч", self.path, e)
            self._keep_bad(text)
            return
        seen: set[int] = set()
        for r in rows:
            if self._sound(r) and r["id"] not in seen:
                seen.add(r["id"])
                self._items.append(r)
        if len(self._items) != len(rows):
            self.log.warning("дошка: пропущено пошкоджених записів: %d; копію залишено поруч", len(rows) - len(self._items))
            self._keep_bad(text)
        nxt = raw.get("next")
        self._next = max([nxt if isinstance(nxt, int) and not isinstance(nxt, bool) else 1, *(i + 1 for i in seen)])
        for r in self._items:                  # ядро зупинилось, поки розмова для задачі створювалась
            if r["state"] in HELD and not r.get("who"):
                r.update(state="open", note=INTERRUPTED)

    @staticmethod
    def _sound(r) -> bool:
        def moment(v):
            return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
        return (isinstance(r, dict) and isinstance(r.get("id"), int) and not isinstance(r["id"], bool) and r["id"] > 0 and r.get("state") in STATES
                and all(isinstance(r.get(k, ""), str) for k in ("name", "body", "link", "by", "said", "answer", "out", "note")) and bool(r.get("name"))
                and moment(r.get("created")) and all(moment(r[k]) for k in ("taken", "seen", "closed", "asked") if k in r)
                and isinstance(r.get("ask", 0), int)
                and (r.get("who") is None or isinstance(r["who"], dict) and all(isinstance(r["who"].get(k), str) for k in ("name", "chat", "via"))))

    def _keep_bad(self, text: str) -> None:
        try:
            self.path.with_name(f"{self.path.stem}.{time.strftime('%Y%m%d-%H%M%S')}.bad").write_text(text, encoding="utf-8")
        except OSError as e:
            self.log.warning("дошка: копію зіпсованого файлу не збережено (%s)", e)

    @contextlib.contextmanager
    def _change(self):
        """Зміна або записана вся, або її не було."""
        with self._lock:
            if self._frozen:
                raise BoardError("Файл дошки не читається; перезапустіть Mozok і спробуйте ще раз.")
            was, nxt = [(r, dict(r)) for r in self._items], self._next
            try:
                yield
                for own, keep in ((True, KEEP_AGENT_CLOSED), (False, KEEP_CLOSED)):
                    closed = sorted((r for r in self._items if r["state"] in CLOSED and self._unread_by_owner(r) == own), key=lambda r: r.get("closed", 0))
                    for r in closed[:max(0, len(closed) - keep)]:
                        if not self._declined(r):          # пам'ятаємо, що цього власник не хоче: знімає лише він, тож їх небагато
                            self._items.remove(r)
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"next": self._next, "items": self._items}, ensure_ascii=False, indent=1), encoding="utf-8")
                tmp.replace(self.path)
            except BaseException as e:
                for r, old in was:
                    r.clear()
                    r.update(old)
                self._items[:] = [r for r, _ in was]
                self._next = nxt
                if isinstance(e, OSError):
                    raise BoardError(f"Зміну не записано: {e}") from e
                raise

    @staticmethod
    def _unread_by_owner(r: dict) -> bool:
        """Текст задачі написав агент, і власник на нього не погоджувався."""
        return bool(r.get("agent")) and not r.get("accepted")

    def _declined(self, r: dict) -> bool:
        return r["state"] == "cancelled" and bool(r.get("link")) and 0 <= self._now() - r.get("closed", 0) < DECLINED_FOR

    def _get(self, tid) -> dict:
        for r in self._items:
            if r["id"] == tid and not isinstance(tid, bool):
                return r
        raise BoardError("Такої задачі на дошці немає.")

    def _room(self, agent: bool) -> None:
        live = [r for r in self._items if r["state"] in ACTIVE]
        if len(live) >= MAX_ACTIVE:
            raise BoardError(f"На дошці вже {MAX_ACTIVE} відкритих задач. Закрийте зайві.")
        if agent and sum(1 for r in live if r.get("agent")) >= MAX_FROM_AGENTS:
            raise BoardError("Агенти вже поставили на дошку забагато задач. Власник має спершу розібрати їх.")

    # ---- власник ----
    def save(self, raw: dict, by: str) -> dict:
        """Нова задача власника або правка тієї, якої ще ніхто не взяв."""
        new = self.fields(raw.get("name"), raw.get("body"), raw.get("link"))
        with self._change():
            if raw.get("id") is not None:
                r = self._get(raw["id"])
                if r["state"] not in ("proposed", "open"):
                    raise BoardError("Цю задачу вже взято або закрито: змінити її текст не можна.")
                r.update(new)
            else:
                self._room(False)
                r = self._new(new, by=OWNER)
        return dict(r)

    def _new(self, fields: dict, by: str, state: str = "open", **more) -> dict:
        r = {"id": self._next, **fields, "state": state, "by": by, "created": round(self._now()), "who": None, **more}
        self._next += 1
        self._items.append(r)
        return r

    def accept(self, tid) -> dict:
        with self._change():
            r = self._get(tid)
            if r["state"] != "proposed":
                raise BoardError("Цю задачу вже розглянуто.")
            r.update(state="open", accepted=True)
        return dict(r)

    def release(self, tid) -> dict:
        """Повернути в чергу: виконавець зник, не впорався, або роботу треба зробити ще раз."""
        with self._change():
            r = self._get(tid)
            if r["state"] not in HELD + CLOSED:
                raise BoardError("Ця задача й так не взята.")
            if r["state"] in CLOSED:
                self._room(False)
            if r.get("agent"):
                r["accepted"] = True           # у чергу її ставить власник, хоч би хто її записав
            r.update(state="open", who=None)
            for k in ("taken", "seen", "closed", *_SPOKEN):
                r.pop(k, None)
        return dict(r)

    def close(self, tid, state: str) -> dict:
        """Власник закриває сам: зроблено або знято."""
        if state not in ("done", "cancelled"):
            raise BoardError("Невідомий стан.")
        with self._change():
            r = self._get(tid)
            if r["state"] in CLOSED:
                raise BoardError("Цю задачу вже закрито.")
            r.update(state=state, closed=round(self._now()))
        return dict(r)

    def remove(self, tid) -> dict:
        with self._change():
            r = self._get(tid)
            if r["state"] not in CLOSED:
                raise BoardError("Спершу закрийте задачу.")
            self._items.remove(r)
        return dict(r)

    def answer(self, tid, text, by: str, ask=None) -> dict:
        """Відповідь на питання агента: розмові Mozok — просто в неї, сесії ззовні — на дошці, вона прочитає сама.
        ask — номер питання, яке власник бачив: «так» на одне питання не має лягти на інше."""
        said = _text(text, MAX_SAID, "Відповідь")
        with self._change():                   # питання закривається до надсилання: друга відповідь водночас отримає відмову
            r = self._get(tid)
            if self._state(r) != "waiting":
                raise BoardError("Агент у цій задачі нічого не питає.")
            if ask != r.get("ask"):
                raise BoardError("Агент тим часом поставив інше питання. Прочитайте його й відповідайте ще раз.")
            chat = self._chat(r["who"])
            if r["who"].get("chat") and chat is None:
                raise BoardError("Розмову цього агента закрито. Поверніть задачу в чергу.")
            r.update(state="taken", answer=said)
        if chat is not None:                   # поза замком: надсилання запускає процес
            try:
                chat.send(said, by)
            except Exception as e:             # noqa: BLE001 — не дійшло: питання знову чекає
                with contextlib.suppress(BoardError), self._change():
                    if r in self._items and r["state"] == "taken" and r.get("ask") == ask and r.get("answer") == said:
                        r.update(state="waiting", asked=chat.seq)      # невдала спроба в стрічці — не відповідь
                        r.pop("answer")
                if isinstance(e, AgentError):
                    raise
                raise BoardError(f"Відповідь не надіслано: {e}") from e
        return dict(r)

    def give(self, tid, by: str, model: str = "", minutes: int = 0) -> dict:
        """Дати задачу новій розмові Mozok: звичайний режим «питати дозволу», за бажанням — з межею часу на хід."""
        with self._change():
            r = self._get(tid)
            if r["state"] != "open":
                raise BoardError("Дати агентові можна лише задачу з черги.")
            r.update(state="taken", who=None, taken=round(self._now()))      # місце зайнято: друге натискання отримає відмову
            for k in _SPOKEN:
                r.pop(k, None)
            task = dict(r)
        reg, chat = self.facade.chats, None
        try:
            chat = reg.create(f"№{task['id']} · {task['name']}"[:60], "", model, "", "manual", {"minutes": minutes} if minutes else None, True)
            with self._change():
                r = self._get(tid)
                if r["state"] != "taken" or r["who"] is not None:
                    raise BoardError("Задачу тим часом змінено.")
                r["who"] = {"name": chat.meta["title"], "chat": chat.meta["id"], "via": ""}
            chat.send(self._prompt(task), by)
        except Exception as e:                 # noqa: BLE001 — не вийшло дати: задача знову в черзі, порожньої розмови немає
            with contextlib.suppress(BoardError), self._change():
                r = self._get(tid)
                if r["state"] == "taken" and (r["who"] is None or chat is not None and r["who"].get("chat") == chat.meta["id"]):
                    r.update(state="open", who=None)
                    r.pop("taken", None)
            if chat is not None and not chat.busy:
                try:
                    reg.close(chat.meta["id"])
                except Exception as x:         # noqa: BLE001
                    self.log.warning("дошка: порожню розмову не закрито: %r", x)
            if isinstance(e, AgentError):
                raise
            raise BoardError(f"Розмову не запущено: {e}") from e
        return {**task, "chat": chat.meta["id"]}

    @staticmethod
    def _prompt(r: dict) -> str:
        return "\n\n".join(x for x in (
            r["name"], r.get("body"), f"Посилання: {r['link']}" if r.get("link") else "",
            f"Це задача №{r['id']} з дошки Mozok, її вже взято за цією розмовою. Коли закінчите, відзвітуйте інструментом mozok_board_report "
            f"(id: {r['id']}, state: done або failed, text: що зроблено, коротко). Якщо без рішення власника далі не можна — state: waiting з питанням у text.") if x)

    # ---- агент ----
    def add(self, who: dict, name, body, link, mine: bool) -> dict:
        """Агент записує на дошку: mine — «я це вже роблю» (доручив власник у розмові), інакше — пропозиція, що чекає на згоду."""
        new = self.fields(name, body, link)
        now = round(self._now())
        with self._change():
            self._room(True)
            self._adds = [x for x in self._adds if 0 <= self._now() - x[0] < HOUR]
            if len(self._adds) >= ADDS_PER_HOUR or sum(1 for x in self._adds if x[1] == _source(who)) >= ONE_PER_HOUR:
                raise BoardError("Агенти записали на дошку забагато задач за годину. Спробуйте пізніше.")
            if new["link"]:
                if not mine and any(r.get("link") == new["link"] and self._declined(r) for r in self._items):
                    raise BoardError("Власник нещодавно зняв задачу з таким посиланням. Не пропонуйте її знову.")
                twin = next((r for r in self._items if r["state"] in ACTIVE and r.get("link") == new["link"]), None)
                if twin:
                    raise BoardError(f"Така задача вже є на дошці: №{twin['id']}" + (f", її робить {twin['who']['name']}." if twin.get("who") else "."))
            r = self._new(new, by=who["name"], agent=True, **({"state": "taken", "taken": now, "seen": now} if mine else {"state": "proposed"}))
            if mine:
                r["who"] = dict(who)
            self._adds.append((self._now(), _source(who)))
        return dict(r)

    def take(self, tid, who: dict) -> dict:
        with self._change():
            r = self._get(tid)
            if r["state"] == "proposed":
                raise BoardError("Цю задачу запропонував агент, і власник ще не погодився. Братися за неї не можна.")
            if r["state"] in HELD:
                if _same(r["who"], who):
                    return dict(r)
                raise BoardError(f"Задачу вже взяв інший агент: {(r['who'] or {}).get('name') or 'розмова запускається'}.")
            if r["state"] != "open":
                raise BoardError("Цю задачу вже закрито.")
            now = round(self._now())
            r.update(state="taken", who=dict(who), taken=now, seen=now)
            for k in _SPOKEN:
                r.pop(k, None)
        return dict(r)

    def _question(self, r: dict, said: str) -> None:
        """Нове питання має свій номер; те саме, повторене до відповіді, новиною не є."""
        if self._state(r) == "waiting" and r.get("said") == said:
            return
        now = self._now()
        self._asks = [x for x in self._asks if 0 <= now - x[0] < HOUR]
        me = _source(r["who"])
        if (len(self._asks) >= ASKS_PER_HOUR or sum(1 for x in self._asks if x[1] == me) >= ONE_PER_HOUR
                or sum(1 for x in self._asks if x[2] == r["id"]) >= TASK_ASKS_PER_HOUR):
            raise BoardError("Забагато питань власникові за годину. Зберіть їх в одне й спитайте пізніше.")
        self._asks.append((now, me, r["id"]))
        chat = self._chat(r["who"])
        r.update(ask=r.get("ask", 0) + 1, asked=chat.seq if chat is not None else 0)      # asked — місце питання в стрічці розмови

    @staticmethod
    def checked(state, text, link) -> tuple[str, str]:
        """Перевірені текст і посилання звіту."""
        if state not in ("working", "waiting", "done", "failed", "back"):
            raise BoardError("Стан: working, waiting, done, failed або back.")
        return _text(text, MAX_SAID, "Текст звіту"), _link(link)

    @staticmethod
    def fields(name, body, link) -> dict:
        return {"name": _name(name), "body": _text(body, MAX_BODY, "Опис задачі", need=False), "link": _link(link)}

    def report(self, tid, who: dict, state: str, text, link) -> dict:
        """Звіт виконавця. back — повернути в чергу; working — рядок про те, що робиться зараз. У відповіді поле `unread` —
        відповідь власника, якої сесія ззовні могла ще не прочитати."""
        said, out = self.checked(state, text, link)
        with self._change():
            r = self._get(tid)
            if r["state"] not in HELD:
                raise BoardError("Ця задача зараз ні за ким: спершу візьміть її (board_take).")
            if not _same(r["who"], who):
                raise BoardError(f"Цю задачу робить інший агент: {(r['who'] or {}).get('name') or 'розмова запускається'}.")
            now = round(self._now())
            if state == "waiting":
                self._question(r, said)
            r.update(said=said, seen=now, **({"out": out} if out else {}))
            r.pop("note", None)
            unread = r.pop("answer", "")
            if who.get("chat"):                # розмова вже отримала відповідь повідомленням
                unread = ""
            if state == "back":
                r.update(state="proposed" if r.get("agent") and not r.get("accepted") else "open", who=None)
                r.pop("taken", None)
            else:
                r["state"] = "taken" if state == "working" else state
                if state in CLOSED:
                    r["closed"] = now
        return dict(r, **({"unread": unread} if unread else {}))

    # ---- читання ----
    def _chat(self, who: dict | None):
        reg = getattr(self.facade, "chats", None)
        return reg.chats.get(who.get("chat")) if reg is not None and who and who.get("chat") else None

    def _state(self, r: dict) -> str:
        """Стан задачі (кликати під замком): питання, на яке власник відповів просто в розмові, уже не чекає."""
        if r["state"] == "waiting" and (chat := self._chat(r["who"])) is not None:
            lost, after = set(), 0             # lost — повідомлення, які до агента не дійшли
            for e in reversed(list(chat.events)):
                if e.get("seq", 0) <= r.get("asked", 0):
                    break
                if e.get("kind") in ("error", "dropped") and e.get("of"):
                    lost.update(e["of"] if isinstance(e["of"], list) else [e["of"]])
                if e.get("kind") == "user" and e.get("seq") not in lost:
                    if after > 50:             # робота давно пішла далі: запам'ятати, бо стрічка довгої розмови коротшає
                        r["state"] = "taken"
                    return "taken"
                after += 1
        return r["state"]

    def asks(self, chat: str) -> bool:
        """Чи чекає ця розмова на відповідь власника за дошкою: таку розмову доручення не закриває."""
        with self._lock:
            return any(self._state(r) == "waiting" for r in self._items if r.get("who") and r["who"].get("chat") == chat)

    def _live(self, r: dict) -> str:
        """Що зараз із розмовою виконавця: working, asks (чекає дозволу), idle (хід скінчився), gone (закрито); порожньо — сесія ззовні."""
        who = r.get("who")
        if r["state"] in CLOSED:
            return "" if not who or not who.get("chat") else "gone" if self._chat(who) is None else "idle"
        if r["state"] not in HELD:
            return ""
        if not who:
            return "working"                   # розмова саме створюється
        if not who.get("chat"):
            return ""
        chat = self._chat(who)
        if chat is None:
            return "gone"
        return "asks" if any(not p["done"] for p in list(chat.pending.values())) else "working" if chat.busy else "idle"

    def _runs(self) -> list[dict]:
        """Доручення за розкладом поруч із задачами: що працює зараз і що було за добу."""
        er = getattr(self.facade, "errands", None)
        if er is None:
            return []
        out = []
        for e in er.describe()["items"]:
            last = e.get("last") or {}
            if e["running"] or self._now() - last.get("at", 0) < 86400:
                out.append({"id": e["id"], "name": e["title"], "running": e["running"], "chat": e["chat"], "at": last.get("at"), "ok": last.get("ok"),
                            "note": last.get("note") or "", "next": None if e["paused"] else e.get("next")})
        return out

    def describe(self) -> dict:
        with self._lock:
            rows = []
            for r in self._items:
                who = r.get("who")
                rows.append({**{k: r.get(k) for k in ("id", "name", "body", "link", "by", "created", "taken", "seen", "closed", "said", "answer", "out", "note", "ask")},
                             "state": self._state(r),
                             "agent": bool(r.get("agent")), "accepted": bool(r.get("accepted")), "live": self._live(r),
                             "who": {"name": who["name"], "chat": who.get("chat") or None} if who else None})
        return {"items": rows, "runs": self._runs(), "max_name": MAX_NAME, "max_body": MAX_BODY, "max_said": MAX_SAID}

    def for_agent(self, me: dict | None = None) -> dict:
        """Дошка для агента. Слова інших агентів сюди не потрапляють: опис є в задач із черги (їх поставив або прийняв
        власник) і у своїх; питання, відповіді й підсумки бачить лише виконавець. Решта — назва, стан і хто робить."""
        with self._lock:
            def row(r):
                mine = _same(r.get("who"), me)
                keys = ("id", "name", "link", "created", "taken", "closed", *(("body",) if r["state"] == "open" or mine else ()), *(_SPOKEN if mine else ()))
                return {**{k: r[k] for k in keys if r.get(k)}, "state": self._state(r),
                        "from": (f"агент {r['by']}" + (", власник погодився" if r.get("accepted") else ", узяв сам")) if r.get("agent") else OWNER,
                        **({"who": r["who"]["name"]} if r.get("who") else {}),
                        **({"yours": True} if mine else {})}
            closed = sorted((r for r in self._items if r["state"] in CLOSED), key=lambda r: r.get("closed", 0), reverse=True)
            return {"tasks": [row(r) for r in self._items if r["state"] in ("open", *HELD)], "recent": [row(r) for r in closed[:10]],
                    "proposed": [{"id": r["id"], "name": r["name"], "from": f"агент {r['by']}"} for r in self._items if r["state"] == "proposed"]}

    def inbox(self) -> list[dict]:
        """Що на дошці чекає на власника: питання агента й пропозиції. Розмови Mozok, що просять дозволу, у «Вхідних» уже є."""
        with self._lock:
            return [{"id": f"board:{r['id']}:" + (str(r.get("ask")) if r["state"] == "waiting" else r["state"]), "kind": "board", "task": r["id"], "ask": r["state"] == "waiting",
                     "name": r["name"], "body": (r.get("said") if r["state"] == "waiting" else r.get("body") or "")[:240],
                     "who": r["who"]["name"] if r.get("who") else r["by"], "since": r.get("seen") or r["created"]}
                    for r in self._items if self._state(r) in ("waiting", "proposed")]

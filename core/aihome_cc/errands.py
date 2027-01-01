"""Доручення агентам за розкладом (AH-203).

Доручення — підказка з розкладом: у свій час ядро відкриває звичайну розмову агента, дає їй знімок стану дому
й надсилає підказку. Підсумок потрапляє у «Вхідні» так само, як підсумок будь-якої розмови.

Межі, щоб фонова робота не нашкодила й не з'їла підписку:
  * розмова — у режимі «питати дозволу»: правки файлів і команди чекають відповіді власника у «Вхідних». Дії в домі
    через шлюз Mozok ідуть за його звичайними правилами: безпечні й ті, на які власник дав агентам сталий чи
    тимчасовий дозвіл, виконуються без запиту, решта чекає схвалення;
  * власні права доручення — лише інструменти, які власник у розмові цього доручення позначив «Завжди дозволяти»
    (AH-295): вони діють і в наступних запусках, поки власник їх не зніме або не змінить завдання чи теку;
  * бюджет обов'язковий і тісніший за бюджет розмови: час або кроки, не більше ERRAND_BUDGET;
  * одночасно працює не більше MAX_RUNNING доручень, решта чекає своєї черги; перші хвилини після старту ядра
    доручення не запускаються (Home Assistant ще під'єднується);
  * розмови доручень займають не більше MAX_ERRAND_CHATS місць зі спільних MAX_CHATS — решта лишається власникові;
  * нового запуску немає, поки попередній ще працює або поки три попередні підсумки не прочитано;
  * пропущений час запуску (ядро не працювало, стояла пауза) не надолужується пізніше ніж через LATE_OK;
  * запуск, що триває довше за свій бюджет часу плюс WAIT_EXTRA (чекає власника чи завис), зупиняється з записом у розмові;
  * доручення не запускає нічого, крім розмови.

Розмови старих запусків: прочитані й без відповідей власника закриваються, коли їх стає KEEP_CHATS; розмова, у якій
власник писав сам, від доручення відв'язується й лишається звичайною розмовою.
"""
from __future__ import annotations
import contextlib
import hashlib
import json
import math
import os
import pathlib
import re
import threading
import time
import uuid

from . import agent_roles, chat_rules, errand_agent, errand_telegram, own_roles, paths
from .agents import DEFAULT_CWD, EFFORTS, MODELS, AgentError
from .chats import MAX_CHATS, ChatError, budget_of
from .jobs import _DAYS, _DAYS_UK, _next_run, _weekly

_FILE = paths.STATE / "errands.json"
MAX_ERRANDS = 20
MAX_PROMPT = 4000
KEEP_CHATS = 3                 # стільки розмов одного доручення живе водночас; прочитані старі закриваються
LATE_OK = 6 * 3600             # запуск, спізнілий більше, пропускається до наступного разу
DEFAULT_BUDGET = {"minutes": 20, "steps": 60}
ERRAND_BUDGET = {"minutes": 120, "steps": 500, "limit": 100}     # стеля бюджету доручення: фонова робота — під тіснішими межами
MAX_RUNNING = 2                # стільки доручень працює водночас
MAX_ERRAND_CHATS = MAX_CHATS - 4     # решта місць розмов — власникові
START_GRACE = 180              # с після старту ядра без запусків
FAIL_SHOWN = 24 * 3600         # стільки невдалий запуск висить проблемою в стані системи
WAIT_EXTRA = 3600              # с понад бюджет часу: запуск, що висить довше (чекає власника чи завис), зупиняється
STALE = "Доручення зупинено: запуск тривав надто довго ({m} хв) — чекав на відповідь або завис. Запустіть його ще раз, коли будете поруч."
STOPPED = "Хід перервано перезапуском Mozok: доручення не закінчило роботу. Запустіть його ще раз або дочекайтесь наступного разу."

BY = "доручення"                # так підписано повідомлення, яке надсилає саме доручення


class ErrandError(AgentError):
    """Помилка з текстом для людини."""


def _hhmm(v) -> str:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(v).strip())
    if not m or not (0 <= int(m[1]) < 24 and 0 <= int(m[2]) < 60):
        raise ValueError(v)
    return f"{int(m[1]):02d}:{m[2]}"


def clean(raw: dict, exists=os.path.isdir, offer=None, was: dict | None = None) -> dict:
    """Опис доручення з того, що надіслало вікно: лише відомі поля, перевірені. Хибне — ErrandError.
    was — записане раніше; offer(provider, model) → (моделі, зусилля); None — моделі Codex не звіряються (спитати його можна не завжди)."""
    if not isinstance(raw, dict):
        raise ErrandError("Доручення: очікується опис із назвою, підказкою й розкладом.")
    title = " ".join(str(raw.get("title") or "").split())[:60]
    prompt = str(raw.get("prompt") or "").strip()
    if not title:
        raise ErrandError("Дайте дорученню назву.")
    if not prompt:
        raise ErrandError("Напишіть, що агент має зробити.")
    if len(prompt) > MAX_PROMPT:
        raise ErrandError(f"Підказка задовга: до {MAX_PROMPT} символів.")
    out = {"title": title, "prompt": prompt}
    try:
        if raw.get("weekly"):
            day, hhmm = _weekly(str(raw["weekly"]))
            out["weekly"] = f"{_DAYS[day]} {_hhmm(str(raw['weekly']).split()[1])}"
        elif raw.get("daily"):
            out["daily"] = _hhmm(raw["daily"])
        else:
            raise ValueError("no schedule")
    except (ValueError, TypeError, AttributeError) as e:
        raise ErrandError("Розклад: щодня о ГГ:ХХ або день тижня й час.") from e
    cwd = str(raw.get("cwd") or "").strip() or DEFAULT_CWD
    if not exists(cwd):
        raise ErrandError(f"Теки {cwd} немає.")
    out["cwd"] = cwd
    role = str(raw.get("role") or "")
    if not agent_roles.known(role):
        raise ErrandError("Такої ролі немає.")
    if role:
        out["role"] = role
    out.update(errand_agent.clean(raw, offer, was))
    try:
        budget = budget_of(raw.get("budget")) if raw.get("budget") is not None else dict(DEFAULT_BUDGET)
    except ChatError as e:
        raise ErrandError(str(e)) from e
    if not (budget.get("minutes") or budget.get("steps")):
        raise ErrandError("Дорученню потрібна межа часу або кроків на хід: без неї фонова робота може з'їсти ліміт підписки.")
    for key, top in ERRAND_BUDGET.items():
        if budget.get(key, 0) > top:
            raise ErrandError(f"Бюджет доручення: {key} — не більше {top}.")
    out["budget"] = budget
    if raw.get("telegram") is True:            # AH-243: підсумок ще й в особистий чат власника
        out["telegram"] = True
    return out


ROLE_LOST = "Роль цього доручення невідома цій версії Mozok. Відкрийте доручення й виберіть роль."
POLICY_KEY = "agents.errand_allow"
POLICIES = ("errand", "run")       # дозвіл «завжди дозволяти», даний у розмові доручення: на всі запуски чи на один
MAX_ALLOW = 40
SEAL_ALLOW = "errand_allow"        # назва печатки (seal.py): хто, що й де має робити без запиту
ALLOW_CHANGED = ("Сталі дозволи доручень не підтверджено печаткою Mozok: жоден із них не діє, доручення знову питають про кожну команду. "
                 "Потрібні дайте заново, коли агент спитає")


def _allow_of(v) -> list[str]:
    """Перелік дозволених інструментів із файла: лише непорожні назви, без повторів."""
    return sorted({x for x in v if isinstance(x, str) and x})[:MAX_ALLOW] if isinstance(v, list) else []


def _task(r: dict) -> str:
    """Відбиток завдання й теки: дозвіл із розмови, що виконувала вже змінене завдання, до нового не потрапляє."""
    cwd = os.path.normcase(os.path.normpath(str(r.get("cwd") or "")))
    return hashlib.sha256((f"{r.get('prompt')}\n{cwd}" + (f"\n{r['role']}" if "role" in r else "") + errand_agent.mark(r)).encode("utf-8")).hexdigest()[:16]


def _same_dir(a, b) -> bool:
    return os.path.normcase(os.path.normpath(str(a or ""))) == os.path.normcase(os.path.normpath(str(b or "")))


class Errands:
    def __init__(self, facade, log, path: pathlib.Path = _FILE, now=time.time, mono=time.monotonic, seal=None):
        self.facade, self.log, self.path, self._now, self._mono = facade, log, path, now, mono
        self._lock = threading.RLock()
        self._starting: set[str] = set()
        self._reserved = 0                     # розмови, що саме створюються: їхні місця вже враховано в стелі
        self._born = mono()                    # відлік від старту — за годинником, який не переводять
        self._recovered = False
        self._frozen = ""                      # файл є, але не читається: нічого не записуємо поверх
        self._items: list[dict] = []
        self.seal = seal                       # seal.Seal або None (тести без печатки)
        self._unchecked: bytes | None = None   # сховище на старті мовчало: цей вміст звіримо перед першою печаткою
        self._sealed: bytes | None = None      # останній вміст, відомий сховищу паролів
        self.notes: list[tuple[str, bool, str]] = []      # рядки журналу; забирає ядро
        self.digest = errand_telegram.Digest(self)        # AH-243: підсумок у Telegram
        raw, text = [], None
        for attempt in range(3):
            try:
                text = path.read_text(encoding="utf-8")
                break
            except FileNotFoundError:
                break
            except OSError as e:               # файл зайнятий (копія, антивірус): це не «зіпсовано», чіпати його не можна
                self._frozen = str(e)
                time.sleep(0.2)
        else:
            log.warning("доручення: файл %s не читається (%s); до перезапуску доручення не працюють і не змінюються", path, self._frozen)
        if text is not None:
            self._frozen = ""
            try:
                raw = json.loads(text)
                if not isinstance(raw, list):
                    raise ValueError("не перелік")
            except ValueError as e:            # зіпсований файл не затирається першим же збереженням
                log.warning("доручення: файл %s зіпсовано (%s); копію залишено поруч", path, e)
                self._keep_bad(text)
                raw = []
        dropped, seen = 0, set()
        for r in raw:
            try:                               # тека могла тимчасово зникнути — це не привід губити доручення
                if not isinstance(r, dict):
                    raise ErrandError("не опис")
                plain = {k: v for k, v in r.items() if k != "role" and (k != "provider" or v in errand_agent.PROVIDERS)}      # роль лишається, як записана: невідома не запускається (role_of), але й не губить доручення
                try:
                    new = clean(plain, exists=lambda p: True)
                except ErrandError:
                    raise
                except AgentError:             # модель чи зусилля, яких уже немає: доручення лишається, на типових
                    new = clean({**plain, "model": "", "effort": ""}, exists=lambda p: True)
                row = {**r, **new}
                if not isinstance(row.get("id"), str) or not row["id"] or row["id"] in seen:
                    raise ErrandError("без id або id повторюється")
                seen.add(row["id"])
                row["chats"] = [c for c in row["chats"] if isinstance(c, str)] if isinstance(row.get("chats"), list) else []
                if not isinstance(row.get("last"), dict) or not isinstance(row["last"].get("at"), (int, float)):
                    row.pop("last", None)
                if not (isinstance(row.get("next"), (int, float)) and math.isfinite(row["next"])):
                    row.pop("next", None)
                row["paused"] = row.get("paused") is True
                row["allow"] = _allow_of(row.get("allow"))
                if "telegram" not in new:
                    row.pop("telegram", None)
                row["tell"] = [x for x in row["tell"] if isinstance(x, dict) and isinstance(x.get("run"), str) and isinstance(x.get("at"), (int, float))] if isinstance(row.get("tell"), list) else []
                self._items.append(row)
            except (AgentError, TypeError, AttributeError, ValueError) as e:
                dropped += 1
                log.warning("доручення: запис пропущено (%s)", e)
        if dropped and text is not None:       # пропущений запис зникне з файлу за першим збереженням — лишити копію
            self._keep_bad(text)
        if seal is not None and not self._frozen:
            self._check_seal()
        self._drop_wide()

    def _allow_payload(self) -> bytes:
        """Що саме запечатано: дозвіл разом із завданням і текою, яким його дали, — підміна підказки теж рахується."""
        return json.dumps(sorted([r["id"], r.get("prompt"), r.get("cwd"), r["allow"], *([r["role"]] if "role" in r else []), *([errand_agent.mark(r)] if errand_agent.mark(r) else [])] for r in self._items if r.get("allow")),
                          ensure_ascii=False).encode("utf-8")

    def _check_seal(self) -> None:
        """Дозвіл, дописаний у файл не через Mozok, — це команди без запиту власникові: такі дозволи не діють. Версій, що
        писали б їх без печатки, не було, тож і ще не запечатаний перелік приймається лише порожнім."""
        was = self._allow_payload()
        st = self.seal.check(SEAL_ALLOW, was)
        if st in ("ok", "off"):
            self._sealed, self._unchecked = (was, None) if st == "ok" else (None, was)
            return
        if any(r.get("allow") for r in self._items):
            for r in self._items:
                r["allow"] = []
            self.notes.append(("errand.allow.unsigned", False, ALLOW_CHANGED))
            self.log.error("доручення: сталі дозволи змінено не через Mozok — жоден із них не діє")
            self._save_quiet()                 # печатка й файл разом: інакше те саме повторювалось би щозапуску
            return
        try:
            self._stamp()
        except ErrandError as e:
            self.log.warning("доручення: дозволи не запечатано (%s)", e)

    def _drop_wide(self) -> None:
        """Дозволи на весь командний рядок, дані до AH-324, уже не діють: потрібні команди власник дозволить поіменно."""
        wide = [r for r in self._items if chat_rules.narrow(r.get("allow")) != (r.get("allow") or [])]
        for r in wide:
            lost = set(r["allow"]) - set(chat_rules.narrow(r["allow"]))
            r["allow"] = chat_rules.narrow(r["allow"])
            if lost & set(chat_rules.COMMAND_TOOLS):
                self.notes.append(("errand.allow", True, f"Доручення «{r['title']}»: дозвіл на будь-яку команду більше не діє — агент спитає про кожну нову команду окремо"))
            if lost - set(chat_rules.COMMAND_TOOLS):
                self.notes.append(("errand.allow", True, f"Доручення «{r['title']}»: загальний дозвіл Codex на мережу чи ширші права більше не діє — агент спитає про кожну адресу окремо"))
        if wide and not self._frozen and self._unchecked is None:      # сховище мовчить — не писати: печатка на старті не збіглась би
            self._save_quiet()

    def _verify(self) -> bool:
        """Сховище мовчало на старті: не запечатати того, чого ніхто не перевірив. False — воно мовчить і досі."""
        if self._unchecked is None or self.seal is None:
            return True
        st = self.seal.check(SEAL_ALLOW, self._unchecked)
        if st == "off":
            return False
        if st == "ok":
            self._sealed = self._unchecked
        elif any(r.get("allow") for r in self._items):
            for r in self._items:
                r["allow"] = []
            self.log.error("доручення: сталі дозволи не підтверджено печаткою — жоден із них не діє")
            self.facade.journal.add("ядро", "errand.allow.unsigned", False, ALLOW_CHANGED)
        self._unchecked = None
        return True

    def _stamp(self) -> bytes | None:
        """Відбиток поточних дозволів — у сховище. Повертає попередній вміст, якщо він змінився (щоб повернути, коли файл
        не запишеться). Сховище зникло посеред роботи — ErrandError, і файл не пишеться."""
        if self.seal is None:
            return None
        if not self._verify():
            return None
        payload = self._allow_payload()
        if payload == self._sealed:
            return None
        before = self._sealed
        try:
            self._sealed = payload if self.seal.stamp(SEAL_ALLOW, payload) else None
        except OSError as e:
            raise ErrandError(str(e)) from e
        return before

    def _keep_bad(self, text: str) -> None:
        try:
            self.path.with_name(f"{self.path.stem}.{time.strftime('%Y%m%d-%H%M%S')}.bad").write_text(text, encoding="utf-8")
        except OSError as e:
            self.log.warning("доручення: копію зіпсованого файлу не збережено (%s)", e)

    def _save(self) -> None:
        if self._frozen:
            raise ErrandError("Файл доручень не читається; перезапустіть Mozok і спробуйте ще раз.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        before = self._stamp()
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self._items, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            if before is not None:             # на диску лишився попередній вміст: сховище має знати саме його
                try:
                    if self.seal.stamp(SEAL_ALLOW, before):
                        self._sealed = before
                except OSError:
                    pass
            raise

    @contextlib.contextmanager
    def _change(self):
        """Зміна від власника: або записана вся, або її не було. Без цього вікно казало б «помилка», а половина змін діяла б."""
        with self._lock:
            self._verify()                     # до знімка: невдалий запис не має повернути щойно відкинуте
            was = [(r, dict(r)) for r in self._items]
            try:
                yield
                self._save()
            except BaseException as e:
                for r, old in was:
                    r.clear()
                    r.update(old)
                self._items[:] = [r for r, _ in was]
                if isinstance(e, OSError):
                    raise ErrandError(f"Зміну не записано: {e}") from e
                raise

    def _save_quiet(self) -> bool:
        """Запис стану з розкладу: збій диска не має зупинити ні крок, ні запуск."""
        try:
            self._save()
            return True
        except (OSError, ErrandError) as e:
            self.log.warning("доручення: стан не записано (%s)", e)
            return False

    def _get(self, eid: str) -> dict:
        for r in self._items:
            if r["id"] == eid:
                return r
        raise ErrandError("Такого доручення немає.")

    @staticmethod
    def when(r: dict) -> str:
        """Розклад словами — для журналу дій."""
        if r.get("weekly"):
            day, hhmm = _weekly(r["weekly"])
            return f"щотижня, {_DAYS_UK[day]} о {hhmm}"
        return f"щодня о {r.get('daily')}"

    def _chats(self, r: dict) -> list:
        """Розмови цього доручення, які ще існують (старіші спершу)."""
        reg = self.facade.chats
        got = [reg.chats.get(c) for c in r.get("chats") or []] if reg is not None else []
        return [c for c in got if c is not None]

    def _all_chats(self) -> list:
        return [c for r in self._items for c in self._chats(r)]

    @staticmethod
    def _owner_spoke(chat) -> bool:
        """Власник продовжив розмову сам: така розмова вже його, а не доручення. Позначка лишається в розмові назавжди."""
        if chat.meta.get("owner_spoke"):
            return True
        if any(e.get("kind") == "user" and not str(e.get("by") or "").startswith(BY) for e in list(chat.events)):
            chat.meta["owner_spoke"] = True
            return True
        return False

    def _detach(self) -> bool:
        """Розмови, де власник писав сам, відв'язати від доручень (викликати під замком). Вони більше не «запуск»."""
        changed = False
        for r in self._items:
            for c in self._chats(r):
                if self._owner_spoke(c):
                    c.meta.pop("errand", None)
                    r["chats"] = [x for x in r["chats"] if x != c.meta["id"]]
                    changed = True
        return changed

    # ---- дозволи між запусками (AH-295) ----
    def policy(self) -> str:
        """«errand» — дозвіл, даний у розмові доручення, діє в усіх наступних запусках (типово: рішення власника
        31.12.2026 — інакше доручення за розкладом щоразу чекало б на людину); «run» — лише в тій розмові."""
        try:
            v = self.facade.config.get(POLICY_KEY)
        except Exception:                # noqa: BLE001
            v = None
        return v if v in POLICIES else "errand"

    def set_policy(self, value: str) -> str:
        if value not in POLICIES:
            raise ErrandError("Невідоме значення: дозвіл діє або в усіх запусках доручення, або в одному.")
        if value == "run":                     # «лише в цьому запуску»: раніше запам'ятане не чекає тихо, поки перемкнуть назад
            with self._lock:
                if any(r.get("allow") for r in self._items):      # нема чого скидати — збій диска не заважає обрати суворіше
                    with self._change():
                        for r in self._items:
                            r["allow"] = []
        self.facade.config.set(POLICY_KEY, value)
        return value

    def rule_changed(self, chat, tool: str, on: bool, by: str = "ui") -> None:
        """Власник у розмові доручення натиснув «Завжди дозволяти» (або зняв дозвіл): запам'ятати в самому дорученні.
        Розмова, від'єднана від доручення (власник писав у ній сам), на доручення вже не впливає."""
        eid = chat.meta.get("errand")
        if not eid or not isinstance(tool, str) or not tool or (on and self.policy() != "errand"):
            return
        with self._lock:
            r = next((x for x in self._items if x["id"] == eid), None)
            have = list(r.get("allow") or []) if r else []
            if r is None or (tool in have) == on or self._owner_spoke(chat):
                return
            title, saved, full = r["title"], False, on and len(have) >= MAX_ALLOW
            if full:
                pass
            elif not on or chat.meta.get("errand_task") == _task(r):      # інакше завдання змінили, поки розмова виконувала попереднє
                r["allow"] = sorted([*have, tool]) if on else [x for x in have if x != tool]
                saved = self._save_quiet()
                if on and not saved:
                    r["allow"] = have          # не записалось — не обіцяємо: наступний запуск спитає
        if full:
            self.facade.journal.add(by, "errand.allow", False, f"Доручення «{title}»: перелік дозволів повний ({MAX_ALLOW}), нового не додано — зніміть зайві на картці доручення")
            return
        if not on and not saved:               # знятий дозвіл уже не діє, але на диску лишився: сказати, а не мовчати
            self.facade.journal.add(by, "errand.allow", False, f"Доручення «{title}»: дозвіл на {chat_rules.short(tool)} знято, але не записано; після перезапуску Mozok перевірте його на картці доручення")
            return
        if not saved:
            self.facade.journal.add(by, "errand.allow", False, f"Доручення «{title}»: дозвіл на {chat_rules.short(tool)} не запам'ятався, наступний запуск спитає знову")
            return
        self.facade.journal.add(by, "errand.allow", True, f"Доручення «{title}»: без запиту в усіх наступних запусках дозволено {chat_rules.short(tool)}" if on
                                else f"Доручення «{title}»: дозвіл на {chat_rules.short(tool)} без запиту знято")

    def forget(self, eid: str, tool: str) -> str:
        """Зняти сталий дозвіл доручення — і з нього самого, і з його розмов, що ще живі."""
        with self._change():
            r = self._get(eid)
            if tool not in (r.get("allow") or []):
                raise ErrandError("Такого дозволу в цього доручення немає.")
            r["allow"] = [x for x in r["allow"] if x != tool]
            live, title = self._chats(r), r["title"]
        for c in live:
            try:
                c.forget(tool)
            except Exception as e:       # noqa: BLE001 — у самому дорученні дозволу вже немає: нові запуски питатимуть
                self.log.warning("доручення %s: дозвіл %s у розмові не знявся: %r", eid, tool, e)
        return title

    # ---- для вікна ----
    def describe(self) -> dict:
        with self._lock:
            rows = []
            for r in self._items:
                live = self._chats(r)
                rows.append({**{k: r.get(k) for k in ("id", "title", "prompt", "daily", "weekly", "cwd", "model", "effort", "budget", "next", "last", "by")},
                             "telegram": r.get("telegram") is True, "telegram_last": {"error": self.digest.errors.get(r["id"], "") if r.get("telegram") is True else ""},
                             "paused": bool(r.get("paused")), "role": agent_roles.role_of(r), "provider": r.get("provider") or "claude", "allow": list(r.get("allow") or []),
                             "running": r["id"] in self._starting or any(c.busy for c in live),
                             "chat": live[-1].meta["id"] if live else None})
        return {"items": rows, "max": MAX_ERRANDS, "models": list(MODELS), "efforts": list(EFFORTS), **errand_agent.offers(getattr(self.facade, "chats", None)), "default_cwd": DEFAULT_CWD,
                "budget_max": dict(ERRAND_BUDGET), "default_budget": dict(DEFAULT_BUDGET), "max_prompt": MAX_PROMPT, "keep": KEEP_CHATS,
                "allow_policy": self.policy(), "roles": agent_roles.describe(),
                "telegram": self.digest.describe()}

    def problems(self) -> list[dict]:
        """Доручення, чий останній запуск не відбувся: рядки для стану системи (звідти — у «Вхідні»). Не довше доби."""
        now = self._now()
        with self._lock:
            lost = [{"id": "errand:" + r["id"], "title": f"Доручення «{r['title']}» не запускається", "detail": own_roles.LOST if own_roles.lost(r) else ROLE_LOST}
                    for r in self._items if agent_roles.role_of(r) == "?" and not r.get("paused")]
            lost += [{"id": "errand:" + r["id"], "title": f"Доручення «{r['title']}» не запускається", "detail": "Mozok не знає агента, якому його доручено. Відкрийте доручення й виберіть агента."}
                     for r in self._items if (r.get("provider") or "claude") not in errand_agent.PROVIDERS and agent_roles.role_of(r) != "?" and not r.get("paused")]
            return lost + [{"id": "errand:" + r["id"], "title": f"Доручення «{r['title']}» не запустилось", "detail": (r.get("last") or {}).get("note", "")}
                    for r in self._items if agent_roles.role_of(r) != "?" and (r.get("provider") or "claude") in errand_agent.PROVIDERS and (r.get("last") or {}).get("ok") is False and not r.get("paused")
                    and now - ((r.get("last") or {}).get("at") or 0) < FAIL_SHOWN]

    # ---- дії власника ----
    def save(self, raw: dict, by: str) -> dict:
        if isinstance(raw, dict) and raw.get("id") and "role" not in raw:      # старіше вікно ролей не знає: мовчання — не «зняти роль»
            with self._lock:
                role = agent_roles.role_of(self._get(str(raw["id"])))
            raw = {**raw, "role": role} if role else raw
        raw = errand_agent.named(raw, self, getattr(self.facade, "chats", None))
        if isinstance(raw, dict) and raw.get("id") and "telegram" not in raw:
            with self._lock:
                raw = {**raw, "telegram": self._get(str(raw["id"])).get("telegram") is True}
        chats = getattr(self.facade, "chats", None)
        was = None
        if isinstance(raw, dict) and raw.get("id"):
            with self._lock:
                was = dict(self._get(str(raw["id"])))
        new = clean(raw, exists=chats.is_folder if getattr(chats, "place", None) is not None else os.path.isdir, offer=getattr(chats, "_offer", None), was=was)      # теку агентів, що живуть окремо, бачать лише вони
        with self._change():
            eid = str(raw.get("id") or "") if isinstance(raw, dict) else ""
            if eid:
                r = self._get(eid)
                if (r.get("daily"), r.get("weekly")) != (new.get("daily"), new.get("weekly")):
                    r.pop("next", None)
                # Дозвіл давали цій задачі в цій теці: інша підказка чи тека — інша задача, і дозволи починаються заново.
                reset = bool(r.get("allow")) and (errand_agent.mark(r) != errand_agent.mark(new) or r.get("prompt") != new.get("prompt") or not _same_dir(r.get("cwd"), new.get("cwd")) or agent_roles.role_of(r) != (new.get("role") or ""))
                if reset:
                    r.pop("allow", None)
                r.pop("daily", None); r.pop("weekly", None); r.pop("role", None); r.pop("provider", None)
                if not r.pop("telegram", None) and new.get("telegram"):
                    self.digest.seen(r)
                r.update(new, edited_by=by)
            else:
                if len(self._items) >= MAX_ERRANDS:
                    raise ErrandError(f"Доручень уже {MAX_ERRANDS}; приберіть зайве.")
                r = {"id": uuid.uuid4().hex[:10], **new, "created": round(self._now()), "by": by, "chats": []}
                self._items.append(r)
            r["next"] = r.get("next") or _next_run(r, self._now())
        return dict(r, **({"allow_reset": True} if eid and reset else {}))

    def remove(self, eid: str) -> str:
        with self._change():
            r = self._get(eid)
            self._items.remove(r)
        return r["title"]

    def with_role(self, role: str) -> int:
        """Скільки доручень мають цю роль (AH-302)."""
        with self._lock:
            return sum(r.get("role") == role for r in self._items)

    def role_changed(self, role: str) -> None:
        """Можливості власної ролі змінюють: сталі дозволи доручень із нею знімаються, як і тоді, коли вибирають іншу роль."""
        with self._lock:
            if any(r.get("role") == role and r.get("allow") for r in self._items):
                with self._change():
                    for r in self._items:
                        if r.get("role") == role:
                            r.pop("allow", None)

    def set_paused(self, eid: str, paused: bool) -> str:
        with self._change():
            r = self._get(eid)
            r["paused"] = bool(paused)
            r.pop("queued", None)
            if not paused:                 # зняли з паузи: наступний запуск — у свій час, не «навздогін»
                r["next"] = _next_run(r, self._now())
                if (r.get("last") or {}).get("ok") is False:
                    r.pop("last", None)
        return r["title"]

    def run_now(self, eid: str, by: str) -> dict:
        """Запуск кнопкою. Власник просить сам, тож пауза всього Mozok тут не заважає; решта меж діє."""
        self._recover_once()
        with self._lock:
            r = self._get(eid)
            self._detach()
            why = self._blocked(r, claim=True)
        if why:
            raise ErrandError(why[0].upper() + why[1:] + ".")
        return self._run(r, by, manual=True)

    # ---- розклад ----
    def _running(self) -> int:
        return len(self._starting | {r["id"] for r in self._items if any(c.busy for c in self._chats(r))})

    def _blocked(self, r: dict, claim: bool = False) -> str:
        """Чому доручення зараз не можна запускати (викликати під замком); порожньо — можна, і тоді воно зайняте за нами."""
        if r["id"] in self._starting or any(c.busy for c in self._chats(r)):
            return "попередній запуск ще працює"
        if self._running() >= MAX_RUNNING:
            return f"уже працює {MAX_RUNNING} доручення — це чекає своєї черги"
        if claim:
            self._starting.add(r["id"])
        return ""

    def _recover_once(self) -> None:
        """Після перезапуску ядра: запуск, який він обірвав, не має зникнути мовчки — його розмова отримує запис про це."""
        with self._lock:
            if self._recovered:
                return
            self._recovered = True
            cut = []
            for r in self._items:
                for c in self._chats(r):
                    if c.busy or c.alive() or self._owner_spoke(c):
                        continue
                    kinds = [e.get("kind") for e in list(c.events)]
                    if "user" not in kinds:
                        continue
                    after = kinds[len(kinds) - kinds[::-1].index("user"):]
                    if not any(k in ("result", "error", "note", "dropped") for k in after):     # хід не мав жодного кінця
                        cut.append(c)
        for c in cut:
            try:
                c.emit("error", text=STOPPED)
            except Exception as e:             # noqa: BLE001
                self.log.warning("доручення: відновлення після перезапуску: %r", e)

    def _stale(self, now: float) -> list:
        """Запуски, що висять довше за бюджет часу з запасом (викликати під замком): чекають власника годинами або зависли."""
        out = []
        for r in self._items:
            last = r.get("last") or {}
            cap = ((r.get("budget") or {}).get("minutes") or ERRAND_BUDGET["minutes"]) * 60 + WAIT_EXTRA
            for c in self._chats(r):
                if c.busy and c.meta["id"] == last.get("chat") and last.get("ok") is True and now - last.get("at", now) > cap:
                    out.append((c, round(cap / 60)))
        return out

    def tick(self) -> int:
        """Запустити доручення, яким час. Викликає двигун завдань; повертає, скільки запущено."""
        if self._frozen:
            return 0
        self._recover_once()
        now = self._now()
        if self._mono() - self._born < START_GRACE:
            return 0
        hold = getattr(self.facade, "lifecycle", None)
        held = bool(hold and hold.held())
        due = []
        with self._lock:
            dirty = self._detach()
            stale = self._stale(now)
        for c, minutes in stale:               # поза замком: зупинка розмови — це процес і запис на диск
            try:
                c.stop()
                c.emit("error", text=STALE.format(m=minutes))
            except Exception as e:             # noqa: BLE001
                self.log.warning("доручення: зупинка завислого запуску: %r", e)
        with self._lock:
            for r in self._items:
                if r.get("paused"):
                    continue
                nxt = r.get("next")
                if not isinstance(nxt, (int, float)) or nxt - now > 8 * 86400:     # немає або годинник перевели назад
                    r["next"], dirty = _next_run(r, now), True
                    continue
                if now < nxt:
                    continue
                if held:
                    r["next"], dirty = _next_run(r, now), True
                    r.pop("queued", None)
                    r["last"] = {"at": round(now), "ok": None, "note": errand_telegram.HELD}
                elif now - nxt > LATE_OK:
                    r["next"], dirty = _next_run(r, now), True
                    note = "пропущено: не дочекалось своєї черги" if r.pop("queued", None) else "пропущено: у час запуску Mozok не працював"
                    r["last"] = {"at": round(now), "ok": None, "note": note}
                else:
                    mine = r["id"] in self._starting or any(c.busy for c in self._chats(r))
                    if not mine and self._blocked(r):
                        r["queued"] = True         # черга: час запуску не зсуваємо, візьмемо на одному з наступних кроків
                        continue
                    r["next"], dirty = _next_run(r, now), True
                    r.pop("queued", None)
                    why = self._blocked(r, claim=True)
                    if why:
                        prev = (r.get("last") or {}).get("chat")       # розмова запуску, що ще триває, лишається в записі
                        r["last"] = {"at": round(now), "ok": None, "note": "пропущено: " + why, **({"chat": prev} if prev else {})}
                    else:
                        due.append(r)
            if dirty:
                self._save_quiet()
        started = 0
        for r in due:                          # окремим потоком: знімок і запуск CLI не затримують завдання ядра
            try:
                threading.Thread(target=self._run_quiet, args=(r,), daemon=True, name=f"errand-{r['id']}").start()
                started += 1
            except Exception as e:             # noqa: BLE001 — потік не стартував: доручення не має лишитись «зайнятим»
                with self._lock:
                    self._starting.discard(r["id"])
                self.log.warning("доручення %s: потік не запущено: %r", r.get("id"), e)
        return started

    def _run_quiet(self, r: dict) -> None:
        try:
            self._run(r, "розклад")
        except ErrandError:
            pass
        except Exception as e:                 # noqa: BLE001 — одне доручення не має зупинити решту
            self.log.warning("доручення %s: %r", r.get("id"), e)

    def _make_room(self, r: dict) -> str:
        """Звільнити місце перед запуском і зайняти його (`_reserved`); повертає причину, чому запускати не можна, або порожньо."""
        reg = self.facade.chats
        with self._lock:
            self._detach()
            live = self._chats(r)
            board = getattr(self.facade, "board", None)
            spare = []                             # прочитані й без запитів — можна закрити; непрочитані лишаються власникові
            for c in live:
                pub = c.public()
                if not c.busy and not pub.get("unread") and not pub.get("waiting") and not (board is not None and board.asks(c.meta["id"])):
                    spare.append(c)
            close = spare[:max(0, len(live) - KEEP_CHATS + 1)]
            if len(live) - len(close) >= KEEP_CHATS:
                return f"{KEEP_CHATS} попередні підсумки ще не прочитано — нового запуску немає"
            if (len(self._all_chats()) - len(close) + self._reserved >= MAX_ERRAND_CHATS
                    or len(reg.chats) - len(close) + self._reserved >= MAX_CHATS):
                return "забагато відкритих розмов — прочитайте й закрийте старі підсумки"
            self._reserved += 1
        for c in close:                            # тепер, коли запуск точно буде; власник міг написати щойно — тоді не чіпати
            if c.busy or self._owner_spoke(c):
                continue
            try:
                reg.close(c.meta["id"])
            except Exception as e:                 # noqa: BLE001
                self.log.warning("доручення: стару розмову не закрито: %r", e)
        return ""

    def _run(self, r: dict, by: str, manual: bool = False) -> dict:
        """Запуск доручення, яке вже зайняте за нами в `_starting` (див. `_blocked`)."""
        reg = self.facade.chats
        eid = r["id"]
        note, ok, chat, reserved = "", True, None, False
        try:
            with self._lock:                   # поки чекали потоку, доручення могли видалити чи поставити на паузу
                gone = r not in self._items or (not manual and r.get("paused"))
            if gone:
                return {"chat": None, "note": ""}
            try:
                role = agent_roles.role_of(r)
                if not agent_roles.known(role):
                    raise ErrandError(own_roles.LOST if own_roles.lost(r) else ROLE_LOST)
                note = self._make_room(r)
                if note:
                    ok = None
                else:
                    reserved = True
                    used = errand_agent.still(r, reg)
                    chat = reg.create(f"{r['title']} · {time.strftime('%d.%m %H:%M', time.localtime(self._now()))}"[:60], r.get("cwd") or "",
                                      *used, "manual", r.get("budget"), True, provider=r.get("provider") or "claude", **({"role": role} if role else {}))
                    chat.meta["errand"], chat.meta["errand_task"] = eid, _task(r)
                    with self._lock:           # розмову записано до першого повідомлення: перезапуск посередині її не загубить
                        if r in self._items:
                            # Сталі дозволи (AH-295) — під тим самим замком, що й запис розмови: щойно знятий сюди не потрапить.
                            self._verify()             # сховище мовчало на старті: чужий дозвіл не має встигнути в запуск
                            if self.policy() == "errand" and r.get("allow"):
                                chat.meta["allow"] = list(r["allow"])
                            r["chats"] = [c.meta["id"] for c in self._chats(r)] + [chat.meta["id"]]
                            self._save_quiet()
                        self._reserved -= 1
                        reserved = False
                    reg.save()
                    if errand_agent.told(r, used):
                        chat.emit("note", text=errand_agent.told(r, used))
                    chat.send(r["prompt"], f"{BY} «{r['title']}»")
            except Exception as e:             # noqa: BLE001 — розклад не має впасти через одне доручення
                note, ok = (str(e) if isinstance(e, AgentError) else repr(e)[:200]), False
                if not isinstance(e, AgentError):
                    self.log.warning("доручення %s: %r", eid, e)
                if chat is not None and not chat.busy:      # розмова створилась, але повідомлення не пішло: порожню не лишаємо
                    try:
                        reg.close(chat.meta["id"])
                    except Exception:          # noqa: BLE001
                        pass
                    chat = None
            with self._lock:
                if r in self._items:
                    if chat or not manual:     # відмова на ручний запуск не затирає запис про справжній останній запуск
                        r["last"] = {"at": round(self._now()), "ok": ok, "note": note, **({"chat": chat.meta["id"]} if chat else {})}
                    r["chats"] = [c.meta["id"] for c in self._chats(r)]
                    self._save_quiet()
        finally:
            with self._lock:
                self._starting.discard(eid)
                if reserved:
                    self._reserved -= 1
        if chat or ok is False:
            try:
                self.facade.journal.add(by, "errand.run", ok is not False, f"Доручення «{r['title']}»: " + ("розмову відкрито" if chat else note))
            except Exception as e:             # noqa: BLE001
                self.log.warning("доручення %s: журнал: %r", eid, e)
        if chat is None and (manual or ok is False):
            raise ErrandError(note[0].upper() + note[1:] + ("" if note.endswith(".") else "."))
        return {"chat": chat.meta["id"] if chat else None, "note": note}

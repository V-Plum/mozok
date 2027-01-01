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
import json
import math
import os
import pathlib
import threading
import time
import uuid

from . import agent_roles, errand_agent, errand_telegram, own_roles, paths
from .agents import DEFAULT_CWD, EFFORTS, MODELS, AgentError
from .jobs import _DAYS_UK, _next_run, _weekly
from .errand_form import DEFAULT_BUDGET, ERRAND_BUDGET, ErrandError, MAX_PROMPT, clean
from .errand_allow import Allowed, SEAL_ALLOW, _allow_of
from .errand_run import KEEP_CHATS, ROLE_LOST, Runs

_FILE = paths.STATE / "errands.json"
MAX_ERRANDS = 20
FAIL_SHOWN = 24 * 3600         # стільки невдалий запуск висить проблемою в стані системи


def _same_dir(a, b) -> bool:
    return os.path.normcase(os.path.normpath(str(a or ""))) == os.path.normcase(os.path.normpath(str(b or "")))


class Errands(Allowed, Runs):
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

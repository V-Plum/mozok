"""Реєстр дій і журнал (API v1).

Дія має рівень ризику:
  safe      — виконується одразу;
  confirm   — інтерфейс питає підтвердження; агент через MCP отримає запит на схвалення;
  dangerous — підтвердження з назвою цілі.
Фізично небезпечних пристроїв (замки, ворота, клапани, сигналізація) у реєстрі немає й не буде.

Кожен запуск пишеться в журнал (state/journal.jsonl): хто, що, з якими параметрами, результат.
"""
from __future__ import annotations
import contextlib
import contextvars
import dataclasses
import itertools
import json
import os
import pathlib
import threading
import time
import traceback

from . import action_params, paths
from typing import Callable

RISKS = ("safe", "confirm", "dangerous")
_JOURNAL = paths.STATE / "journal.jsonl"
_JOURNAL_KEEP = 3000
_INTENTS = paths.STATE / "actions_running.json"
INTERRUPTED = "Ядро перезапустилось під час цієї дії: невідомо, чи вона завершилась. Перевірте стан самі; повторно Mozok її не запускає."


def when(ts) -> str:
    """«14:05 31.12» для тексту про перервану дію; порожньо, якщо часу немає чи він зіпсований."""
    try:
        if isinstance(ts, bool) or not isinstance(ts, (int, float)) or ts <= 0:
            return ""
        return time.strftime("%H:%M %d.%m", time.localtime(ts))
    except (ValueError, OverflowError, OSError):
        return ""


def interrupted(started=None) -> str:
    at = when(started)
    return INTERRUPTED.replace("цієї дії:", f"цієї дії (розпочато о {at}):") if at else INTERRUPTED


def _what(r: dict) -> str:
    """Дія поза реєстром своєї назви в журналі не має: називаємо її в самому рядку."""
    p = r.get("params") if isinstance(r.get("params"), dict) else {}
    return f"{p['title']} — {p.get('target', '')}. " if r.get("id") == "mcp.call" and isinstance(p.get("title"), str) else ""


class ActionError(Exception):
    """Дія відмовилась виконуватись; текст показується користувачеві як є."""


@dataclasses.dataclass
class Action:
    id: str
    title: str
    risk: str
    summary: str                    # що станеться — показується у вікні підтвердження
    run: Callable[[dict], str]      # повертає короткий результат; ActionError → відмова
    target: str = ""                # назва цілі (для dangerous — її треба ввести)
    preview: Callable[[dict], list[str]] | None = None      # що сталося б (AH-232): лише читає; рядки для запиту власникові
    params: dict[str, str] | None = None                    # які параметри приймає (action_params.py); {} — жодних, None — старий плагін не сказав

    def public(self) -> dict:
        return {"id": self.id, "title": self.title, "risk": self.risk,
                "summary": self.summary, "target": self.target, **({} if self.params is None else {"params": self.params})}


# Звідки прийшла дія агента (AH-238): {"chat": розмова, "approval": запит на дозвіл, "rows": що вже записано}. Ставить вхід
# запиту (http_agents, http_approvals); журнал додає це до рядків агента сам, тож виконавцям дій знати про розмови не треба.
ORIGIN: contextvars.ContextVar[dict | None] = contextvars.ContextVar("mozok_origin", default=None)


class Journal:
    def __init__(self, path: pathlib.Path = _JOURNAL):
        self.path = path
        self._lock = threading.Lock()
        self.on_unknown = None              # unknowns.Unknowns.add: рядки з невідомим підсумком — ще й у «Вхідні» (AH-270)

    def add(self, actor: str, action: str, ok: bool | None, result: str, params: dict | None = None):
        """ok: True — виконано, False — не вдалося, None — невідомо (ядро зупинилось посеред дії)."""
        params, origin = dict(params or {}), ORIGIN.get()
        if actor.startswith("mcp:") or action.startswith("mcp."):
            for k in ("chat", "approval"):       # параметри дії обирає агент: свою розмову чи чужий запит він собі не припише
                params.pop(k, None)
                if origin and origin.get(k):
                    params[k] = origin[k]
            if origin is not None:
                origin.setdefault("rows", []).append((action, ok))
        rec = {"ts": time.time(), "actor": actor, "action": action, "ok": ok,
               "result": result, "params": params}
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if ok is None and self.on_unknown is not None:
            try:
                self.on_unknown(rec)
            except Exception:                # noqa: BLE001 — рядок уже в журналі; через «Вхідні» дія не падає
                pass
        return rec

    def tail(self, limit: int = 100) -> list[dict]:
        with self._lock:
            try:
                lines = self.path.read_text(encoding="utf-8").splitlines()
            except OSError:
                return []
            if len(lines) > _JOURNAL_KEEP * 2:      # не дати файлу рости без меж
                lines = lines[-_JOURNAL_KEEP:]
                self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                try:                                 # з якого часу журнал повний (AH-294): за кількістю рядків цього не видно
                    self.path.with_suffix(".trim").write_text(str(json.loads(lines[0])["ts"]), encoding="utf-8")
                except (OSError, ValueError, KeyError, TypeError):
                    pass
        out = []
        for line in lines[-limit:]:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out[::-1]


    def since(self) -> float | None:
        """Коли зроблено найстаріший рядок, що лишився після скорочення; None — журнал ще не скорочували."""
        try:
            return float(self.path.with_suffix(".trim").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


class ActionRegistry:
    def __init__(self, journal: Journal, log, intents: pathlib.Path | None = _INTENTS, mask: Callable[[dict], dict] = dict, scrub: Callable[[dict, str], str] = lambda _p, text: text):
        """mask — параметри дії такими, якими їх можна записати: схоже на секрет приховано (AH-340); scrub — те саме для тексту підсумку."""
        self.journal, self._mask, self._scrub = journal, mask, scrub
        self.log = log
        self._actions: dict[str, Action] = {}
        self._running: set[str] = set()
        self._lock = threading.Lock()
        self._intents_path, self._intents = intents, {}
        self._n = itertools.count(1)
        self._retry = False                   # позначка не знялась: спробуємо ще
        self.recovered: list[str] = []        # дії, які застав минулий збій: про них рядок у журналі вже є
        self._unread = False                  # перелік розпочатого не прочитався: перезаписувати його не можна
        try:
            self._recover()
        except Exception as e:                # noqa: BLE001 — звіт про минулий збій не має завадити ядру стартувати
            self.log.warning("дії: перелік розпочатого не розібрано (%r)", e)

    # ---- «почато» на диску (AH-260): після збою видно, яку дію він застав ----
    def _recover(self) -> None:
        """Дії, які застав минулий збій ядра: у журнал як «невідомо», а не «не вдалося». Нічого не перезапускає.
        Файл не читається (зайнятий) — його не чіпаємо й пробуємо ще раз перед першою позначкою."""
        if self._intents_path is None:
            return
        left = self._read_left()
        self._unread = left is None
        if left is None:
            return
        for key, r in left.items():
            if not (isinstance(r, dict) and isinstance(r.get("id"), str)):
                continue
            params = r.get("params") if isinstance(r.get("params"), dict) else None
            if params and r["id"] != "mcp.call" and r.get("v") != 2:      # позначка з версії до AH-340: параметри й підсумок у ній відкриті
                if isinstance(r.get("result"), str):
                    r = dict(r, result=self._scrub(params, r["result"]))
                params = {"args": self._mask(params)}
                r = dict(r, params=params, v=2)
            known = isinstance(r.get("result"), str)      # дія тоді завершилась, не записався лише рядок журналу
            ok = r.get("ok") if known and isinstance(r.get("ok"), bool) else None
            self.log.warning("дію %s (%s) застав перезапуск ядра: %s", r["id"], r.get("actor"),
                             "підсумок дописано в журнал" if known else "чи виконалась — невідомо")
            try:
                self.recovered.append(r["id"])
                self.journal.add(str(r.get("actor") or "ядро"), r["id"], ok, (r["result"] + " (запис дописано після перезапуску ядра)") if known else _what(r) + interrupted(r.get("started")), params)
            except Exception as e:                        # noqa: BLE001 — журнал зайнятий: позначка лишається до наступного старту
                self.log.warning("дії: запис про перервану дію %s не потрапив у журнал (%r)", r["id"], e)
                self._intents.setdefault("~" + str(key).lstrip("~"), r)
        try:
            self._write_intents()
        except Exception as e:                            # noqa: BLE001
            self.log.warning("дії: перелік розпочатого не очищено (%r)", e)

    def _read_left(self) -> dict | None:
        """Позначки з минулого запуску. {} — їх немає або файл зіпсований (починаємо заново); None — прочитати не
        вдалося, і файл треба лишити як є."""
        err = None
        for _ in range(6):
            try:
                raw = self._intents_path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return {}
            except OSError as e:                          # Windows: файл саме читає антивірус чи копія
                err = e
                time.sleep(0.05)
                continue
            try:
                left = json.loads(raw)
            except ValueError as e:
                self.log.warning("дії: перелік розпочатого зіпсований, починаю заново (%r)", e)
                return {}
            return left if isinstance(left, dict) else {}
        self.log.warning("дії: перелік розпочатого не прочитано (%r)", err)
        return None

    def _write_intents(self) -> None:
        if self._intents_path is None:
            return
        data = json.dumps(self._intents, ensure_ascii=False)
        for attempt in range(6):
            try:
                self._intents_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self._intents_path.with_suffix(".tmp")
                with tmp.open("w", encoding="utf-8") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())                  # позначка має пережити й вимкнення живлення
                tmp.replace(self._intents_path)
                return
            except OSError:
                if attempt == 5:
                    raise
                time.sleep(0.03)

    def _mark(self, key: str, rec: dict | None) -> None:
        """Позначка — для чесного звіту після збою; через неї дія не скасовується й не зависає."""
        with self._lock:
            try:
                if self._unread:
                    self._recover()
                if rec is None:
                    self._intents.pop(key, None)
                else:
                    self._intents[key] = rec
                if self._unread:                          # старі позначки ще не прочитано: не затираємо їх
                    self.log.warning("дії: позначку «почато» для %s не записано — перелік розпочатого недоступний", key)
                    return
                self._write_intents()
            except Exception as e:                        # noqa: BLE001
                if rec is not None:
                    self._intents.pop(key, None)          # запис, що не лягає на диск, не має ламати наступні
                elif not self._retry:                     # інакше наступний старт сказав би «невідомо» про дію, що закінчилась
                    self._retry = True
                    self._later(0)
                self.log.warning("дії: позначку «почато» не записано (%r)", e)

    def _later(self, n: int) -> None:
        t = threading.Timer((2, 10, 60, 300)[min(n, 3)], self._clean, args=(n + 1,))
        t.daemon = True
        t.start()

    def _clean(self, n: int = 0) -> None:
        """Дописати на диск, що дії закінчились (коли того разу файл був зайнятий)."""
        with self._lock:
            if not self._retry or self._unread:
                return
            try:
                self._write_intents()
                self._retry = False
            except Exception:                             # noqa: BLE001
                self._later(n)

    @contextlib.contextmanager
    def begun(self, action: str, actor: str, params: dict | None = None):
        """Позначка «почато» для дії поза реєстром: після збою ядра в журналі буде «невідомо», а не тиша (AH-270)."""
        key = f"{action}:{next(self._n)}"
        self._mark(key, {"id": action, "actor": actor, "params": params or {}, "started": time.time()})
        try:
            yield
        finally:
            self._mark(key, None)

    def running(self) -> list[str]:
        """Назви дій, які виконуються зараз."""
        with self._lock:
            return [self._actions[i].title for i in self._running if i in self._actions]

    def register(self, action: Action):
        if action.risk not in RISKS:
            raise ValueError(f"невідомий рівень ризику: {action.risk}")
        action_params.check_spec(action.params)
        self._actions[action.id] = action

    def list(self) -> list[dict]:
        with self._lock:
            return [dict(a.public(), running=a.id in self._running) for a in self._actions.values()]

    def preview(self, action_id: str, params: dict | None = None) -> list[str]:
        """Наслідки дії без виконання; дія, яка їх не описує, — порожньо."""
        action = self._actions.get(action_id)
        got = action.preview(params or {}) if action and action.preview else None
        return [got] if isinstance(got, str) else list(got or [])

    def run(self, action_id: str, actor: str, params: dict | None = None,
            confirmed: bool = False) -> dict:
        """Блокуючий запуск (кличеться з пулу потоків). Повертає запис журналу."""
        action = self._actions.get(action_id)
        if action is None:
            raise KeyError(action_id)
        params = params or {}
        if action.risk != "safe" and not confirmed:
            raise PermissionError("дія потребує підтвердження")
        if why := action_params.problem(action.params, params):
            raise ActionError(why)
        told = {"args": self._mask(params)} if params else {}      # окремо від полів самого журналу: назви параметрів обирає той, хто просить
        with self._lock:
            if action_id in self._running:
                raise ActionError("Ця дія вже виконується.")
            self._running.add(action_id)
        mark = {"id": action_id, "actor": actor, "params": told, "started": time.time(), "v": 2}
        self._mark(action_id, mark)
        try:
            result, ok = action.run(params), True
        except ActionError as e:
            result, ok = str(e), False
        except Exception as e:
            if params:                             # текст помилки може нести значення параметра будь-яким шматком: лишаємо вид і місце
                at = traceback.extract_tb(e.__traceback__)[-1]
                self.log.error("дія '%s' впала: %s (%s:%s)", action_id, type(e).__name__, pathlib.Path(at.filename).name, at.lineno)
                result, ok = f"Помилка: {type(e).__name__}", False
            else:
                self.log.exception("дія '%s' впала", action_id)
                result, ok = f"Помилка: {e!r}", False
        finally:
            with self._lock:
                self._running.discard(action_id)
        result = self._scrub(params, result) if params and isinstance(result, str) else result
        self.log.info("дія %s (%s): %s — %s", action_id, actor, "ok" if ok else "відмова", result)
        try:
            rec = self.journal.add(actor, action_id, ok, result, told)
        except Exception as e:                 # noqa: BLE001 — журнал зайнятий чи диск повний: підсумок не має загубитись
            self.log.error("дія %s: запис у журнал не вдався (%r); підсумок допишеться після перезапуску ядра", action_id, e)
            self._mark(f"~{action_id}:{mark['started']}", dict(mark, ok=ok, result=result))
            rec = {"ts": time.time(), "actor": actor, "action": action_id, "ok": ok, "result": result, "params": told}
        self._mark(action_id, None)            # після запису в журнал: збій між ними дасть «невідомо», а не тишу
        return rec

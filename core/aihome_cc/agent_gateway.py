"""Шлюз агентів (AH-164): інструменти MCP Mozok і запити на схвалення.

Агент (Claude Code, Codex, помічник) бачить Mozok через MCP-проксі `mcp_server.py`, а той ходить сюди:
`GET /api/agent/tools`, `POST /api/agent/call` з окремим токеном агента (`state/agent_token`).
Цей токен діє ЛИШЕ на ці два маршрути: схвалити запит, змінити налаштування чи рівні ризику ним
не можна — це робить власник у вікні застосунку (або з під'єднаного пристрою).

Рівні ризику ті самі, що в застосунку, і беруться з реєстрів ядра (дії, завдання):
  safe      — виконується одразу;
  confirm   — створюється запит на схвалення; після «Дозволити» ядро саме виконує САМЕ ТЕ, що
              було в запиті (інструмент і параметри зафіксовані), один раз;
  dangerous — через MCP не виконується ніколи.
Запити лежать у `state/approvals.json` і переживають перезапуск ядра; несхвалений за 15 хв — згорає.
Фізично небезпечних пристроїв (замки, ворота, клапани) тут немає й не буде.
"""
from __future__ import annotations
import json
import os
import pathlib
import re
import secrets
import threading
import time

from . import paths
from . import data as data_mod
from . import eyes as eyes_mod
from . import foresee
from . import ha_ops as ops_mod
from . import ha_tools as ha_mod
from . import network as net_mod
from . import agent_roles as roles_mod
from . import skills as skills_mod
from . import onboarding as setup_mod
from . import adapt as adapt_mod
from . import state as state_mod
from .actions import ORIGIN, ActionError, when as _when

_STORE = paths.STATE / "approvals.json"
_RULES = paths.STATE / "approval_rules.json"
MAX_RULES = 100
TOKEN_FILE = paths.STATE / "agent_token"
TTL_SEC = 15 * 60
KEEP_DECIDED = 30
MAX_PENDING = 12
MAX_TEXT = 4000


ASKED_IN: dict[str, str] = {}      # запит на дозвіл → розмова, що його створила; після перезапуску ядра посилання просто немає


class GatewayError(Exception):
    """Відмова з текстом для агента (і людини)."""


def load_agent_token() -> str:
    try:
        tok = TOKEN_FILE.read_text(encoding="ascii").strip()
        if len(tok) >= 32:
            return tok
    except OSError:
        pass
    tok = secrets.token_urlsafe(32)
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(tok, encoding="ascii")
    return tok


BEGIN_FAILED = "Позначку «почато» не вдалося записати, тому дію не розпочато. Спробуйте ще раз."
INTERRUPTED_BEFORE = "Ядро перезапустилось до виконання: дію не розпочато. Запит можна повторити."
INTERRUPTED_RUNNING = ("Ядро перезапустилось під час виконання: невідомо, чи дія завершилась. Перевірте стан самі; "
                       "повторно Mozok її не запускає.")


class Approvals:
    """Запити на схвалення. Стан: pending → approved → done | failed; pending → denied | expired.
    unknown — ядро зупинилось, коли дію вже було розпочато (AH-260): виконалась вона чи ні, невідомо."""

    def __init__(self, path: pathlib.Path = _STORE, ttl: float = TTL_SEC, now=time.time):
        self.path, self.ttl, self._now = path, ttl, now
        self._lock = threading.RLock()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            self._items: list[dict] = [r for r in raw if isinstance(r, dict) and r.get("id")]
        except (OSError, ValueError):
            self._items = []
        changed = False
        self.interrupted: list[dict] = []   # що застав перезапуск ядра — для журналу
        for r in self._items:               # ядро впало між «дозволено» й кінцем виконання — удруге не запускаємо ніколи
            if r.get("state") == "approved":
                if r.get("started"):        # дію вже було розпочато: казати «не вдалося» було б неправдою
                    at = _when(r["started"])
                    r.update(state="unknown", ok=None, result=INTERRUPTED_RUNNING.replace(
                        "під час виконання:", f"під час виконання (розпочато о {at}):") if at else INTERRUPTED_RUNNING)
                else:
                    r.update(state="failed", ok=False, result=INTERRUPTED_BEFORE)
                self.interrupted.append(dict(r))
                changed = True
        if changed:
            try:
                self._save()
            except OSError:                 # не записалось — наступний старт побачить те саме й повторить
                pass

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            f.write(json.dumps(self._items, ensure_ascii=False, indent=1))
            f.flush()
            os.fsync(f.fileno())            # «дозволено» й «почато» мають пережити вимкнення живлення (AH-260)
        tmp.replace(self.path)

    def _sweep(self) -> None:
        now, changed = self._now(), False
        for r in self._items:
            if r["state"] == "pending" and now > r["expires"]:
                r.update(state="expired", decided_at=now)
                changed = True
        decided = [r for r in self._items if r["state"] != "pending"]
        if len(decided) > KEEP_DECIDED:
            drop = {r["id"] for r in decided[:-KEEP_DECIDED]}
            self._items = [r for r in self._items if r["id"] not in drop]
            changed = True
        if changed:
            self._save()

    def request(self, actor: str, tool: str, args: dict, title: str, target: str, summary: str,
                risk: str, rule: dict | None = None) -> tuple[dict, bool]:
        """Повертає (запис, чи він новий)."""
        # Зображення дістане лише та розмова, що просила: вона — у самому записі, бо власник може вирішити ще до кінця виклику,
        # а ядро — перезапуститись. Решта дій однакові для всіх: дві розмови просять той самий перезапуск — запит один.
        chat = ((ORIGIN.get() or {}).get("chat") or "") if tool in eyes_mod.MCP_TOOLS else ""
        with self._lock:
            self._sweep()
            for r in self._items:           # той самий запит повторно — той самий запис, без дублів
                if r["state"] == "pending" and (r["actor"], r["tool"], r["args"], r.get("chat") or "") == (actor, tool, args, chat) and (r.get("rule") is None) == (rule is None):      # запит майстра не позичає чужої кнопки «завжди»
                    return dict(r), False
            if sum(r["state"] == "pending" for r in self._items) >= MAX_PENDING:
                raise GatewayError("Забагато запитів чекає на схвалення. Дочекайтеся рішення власника.")
            now = self._now()
            rec = {"id": "ap_" + secrets.token_hex(6), "created": now, "expires": now + self.ttl, "actor": actor, "chat": chat,
                   "tool": tool, "args": args, "title": title, "target": target, "summary": summary, "risk": risk,
                   "rule": rule,       # сталий дозвіл, який можна дати на цю дію; None — лише разовий
                   "state": "pending", "decided_by": None, "decided_at": None, "ok": None, "result": None}
            self._items.append(rec)
            self._save()
            return dict(rec), True

    def describe(self, rid: str, effects: list[str]) -> dict | None:
        """Доповнити запит, що чекає, рядками «що сталося б». Порожньо — теж відповідь: пораховано, казати нічого."""
        with self._lock:
            for r in self._items:
                if r["id"] == rid and r["state"] == "pending":
                    r["effects"] = [{"note": x} for x in effects]
                    try:
                        self._save()
                    except OSError:              # запит уже збережено; без пояснення він так само дійсний
                        pass
                    return dict(r)
        return None

    def get(self, rid: str) -> dict:
        with self._lock:
            self._sweep()
            for r in self._items:
                if r["id"] == rid:
                    return dict(r)
        raise KeyError(rid)

    def pending(self) -> list[dict]:
        with self._lock:
            self._sweep()
            return [dict(r) for r in self._items if r["state"] == "pending"]

    def recent(self, limit: int = 20) -> list[dict]:
        with self._lock:
            self._sweep()
            return [dict(r) for r in self._items if r["state"] != "pending"][-limit:][::-1]

    def decide(self, rid: str, approve: bool, by: str) -> dict:
        """Рішення власника. Одноразове: вирішений чи згорілий запит удруге не вирішується."""
        with self._lock:
            self._sweep()
            for r in self._items:
                if r["id"] == rid:
                    if r["state"] != "pending":
                        raise GatewayError("Запит уже вирішено або він згорів.")
                    r.update(state="approved" if approve else "denied", decided_by=by, decided_at=self._now())
                    try:
                        self._save()
                    except OSError as e:     # на диску рішення немає — і в пам'яті не має бути: інакше запит завис би назавжди
                        r.update(state="pending", decided_by=None, decided_at=None)
                        raise GatewayError(DECIDE_FAILED) from e
                    return dict(r)
        raise KeyError(rid)

    def begin(self, rid: str) -> None:
        """Позначити на диску, що дію розпочато, — до самої дії. Не записалось — дія не починається."""
        with self._lock:
            for r in self._items:
                if r["id"] == rid:
                    r["started"] = self._now()
                    try:
                        self._save()
                    except OSError as e:
                        r.pop("started", None)      # на диску цього немає — і в пам'яті не має бути
                        raise GatewayError(BEGIN_FAILED) from e
                    return
        raise KeyError(rid)

    def finish(self, rid: str, ok: bool, result: str) -> dict:
        with self._lock:
            for r in self._items:
                if r["id"] == rid:
                    r.update(state="done" if ok else "failed", ok=ok, result=result)
                    try:
                        self._save()
                    except OSError:          # дію вже виконано: підсумок має дійти, а на диск він ляже з наступним записом
                        pass
                    return dict(r)
        raise KeyError(rid)


DECIDE_FAILED = "Рішення не записалось на диск, запит ще чекає. Спробуйте ще раз."
MAX_FAIL = 500                 # стільки тексту помилки йде в журнал
FAIL_AGAIN = 600
MAX_RULE_MINUTES = 24 * 60     # довший «тимчасовий» дозвіл — це вже сталий: його дають свідомо
SEAL_RULES = "approval_rules"
RULES_CHANGED = ("Сталі дозволи агентів змінено не через Mozok: жоден із них не діє, агенти знову питають про кожну дію. "
                 "Потрібні дозволи дайте заново, коли агент попросить")


class Rules:
    """Сталі дозволи (AH-168): дія, яку агенти виконують без запиту. Прив'язані до дії, не до агента."""

    def __init__(self, path: pathlib.Path = _RULES, now=time.time, seal=None):
        self.path, self._now = path, now
        self._lock = threading.RLock()
        self.seal = seal                    # seal.Seal або None (тести без печатки)
        self.changed = False                # файл змінено чи стерто не через Mozok: жоден дозвіл із нього не діє (AH-287)
        self.notes: list[tuple[str, bool, str]] = []      # рядки журналу; забирає AgentGateway
        raw, there = None, True
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            there = False
        except (OSError, ValueError):
            pass
        listed = raw if isinstance(raw, list) else []
        # Запис із незрозумілим терміном не стає сталим дозволом — він просто не діє.
        self._items: list[dict] = [r for r in listed if isinstance(r, dict) and r.get("key") and ("until" not in r or self._timed(r["until"]))]
        self._disk: bytes | None = None     # вміст, який лежить на диску й відомий сховищу; None — змінено не через Mozok або печатки немає
        if seal is None:
            return
        # Сталий дозвіл, дописаний у файл не через Mozok, — це дія агента без запиту власникові. Печатка (seal.py)
        # лежить лише в сховищі паролів: вигляд файла той самий, що й раніше. Відсутній файл і порожній — одне й те
        # саме, і перший запуск із печаткою запечатує й «порожньо»: файл, якого не було, не з'явиться «як зі старої версії».
        was = self._payload(listed)
        st = seal.check(SEAL_RULES, was)
        if st == "bad" or (st == "ok" and there and not isinstance(raw, list)):
            self.changed, self._items = True, []
            self.notes.append(("mcp.rules.unsigned", False, RULES_CHANGED))
            return
        if st == "ok":
            self._disk = was
        try:
            if st == "new" and not there:
                if seal.stamp(SEAL_RULES, was):
                    self._disk = was
            elif there and (st == "new" or (st == "ok" and listed != self._items)):      # файл із версії без печатки або з непридатними рядками: запечатуємо те, що діє
                if st == "new":             # спершу печатка на те, що лежить: невдалий запис нижче поверне сховищу саме її
                    if not seal.stamp(SEAL_RULES, was):
                        return
                    self._disk = was
                if listed != self._items:
                    self._save()
                if st == "new" and self._disk is not None:
                    self.notes.append(("mcp.rules.seal", True, "Сталі дозволи агентів запечатано: зміни не через Mozok тепер буде видно"))
        except OSError:
            pass

    @staticmethod
    def _payload(items) -> bytes:
        return json.dumps(items, ensure_ascii=False, sort_keys=True).encode("utf-8")

    def _save(self) -> None:
        """Відбиток у сховище, потім файл. Сховище щойно зникло (SealDown, це OSError) — нічого не записано. Файл не
        записався — сховищу повертаємо відбиток того, що Mozok записав востаннє, а не того, що зараз лежить на диску:
        інакше підмінений файл, який не дає себе переписати, отримав би печатку від самого ядра."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = self._payload(self._items)
        mac = self.seal.stamp(SEAL_RULES, payload) if self.seal is not None else None
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self._items, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            if mac and self._disk is not None:
                try:
                    self.seal.stamp(SEAL_RULES, self._disk)
                except OSError:
                    pass
            raise
        self._disk = payload if mac else None
        self.changed = False                # власник щойно сам змінив дозволи: файл знову з печаткою

    def accept(self) -> None:
        """Власник прочитав «змінено не через Mozok» і лишає те, що діє зараз (зі зміненого файла не взято нічого)."""
        with self._lock:
            self._save()

    @staticmethod
    def _timed(v) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0

    def _sweep(self) -> None:
        """Тимчасовий дозвіл (AH-240) зникає сам, щойно сплив його термін. Термін, довший за найбільший можливий, —
        ознака переведеного назад годинника: такий дозвіл теж не діє."""
        now = self._now()
        live = [r for r in self._items if "until" not in r or now < r["until"] <= now + MAX_RULE_MINUTES * 60 + 60]
        if len(live) != len(self._items):
            self._items = live
            try:
                self._save()
            except OSError:               # у пам'яті вже вужче, ніж на диску; запишеться з наступною зміною
                pass

    def has(self, key: str, errand: bool = False) -> bool:
        """errand — питає розмова доручення (AH-244): їй досить лише дозволу, який власник окремо позначив для доручень."""
        with self._lock:
            self._sweep()
            return any(r["key"] == key and (not errand or r.get("errands") is True) for r in self._items)

    def set_errands(self, key: str, on: bool) -> dict:
        """Чи діє цей дозвіл і в дорученнях, які агент виконує без власника. Позначає той, хто може давати сталі
        дозволи: власник у вікні або пристрій із повним доступом."""
        with self._lock:
            self._sweep()
            for r in self._items:
                if r["key"] == key:
                    was = r.get("errands") is True
                    if on:
                        r["errands"] = True
                    else:
                        r.pop("errands", None)
                    try:
                        self._save()
                    except OSError:       # не записалось — не діє: у пам'яті не має лишитись ширший дозвіл, ніж на диску
                        r.pop("errands", None)
                        if was:
                            r["errands"] = True
                        raise
                    return dict(r)
        raise KeyError(key)

    def temporary(self, key: str) -> bool:
        with self._lock:
            return any(r["key"] == key and "until" in r for r in self._items)

    def list(self) -> list[dict]:
        with self._lock:
            self._sweep()
            return [dict(r) for r in self._items]

    def add(self, rule: dict, by: str, minutes: int | None = None) -> dict:
        """`minutes` — тимчасовий дозвіл. Сталий важить більше: тимчасовим його не вкоротити; повторний тимчасовий
        лише подовжує термін. Повертає правило, яким воно стало."""
        with self._lock:
            self._sweep()
            until = round(self._now() + minutes * 60) if minutes else None
            for r in self._items:
                if r["key"] == rule["key"]:
                    if "until" in r and (until is None or until > r["until"]):
                        # тимчасовий став сталим: позначку «і в дорученнях» давали на строк, сталому її ставлять окремо
                        keep = dict(r)
                        r.update(until=until, by=by) if until else (r.pop("until"), r.pop("errands", None), r.update(by=by))
                        try:
                            self._save()
                        except OSError:   # не записалось — не діє: у пам'яті не має лишитись ширший дозвіл, ніж на диску
                            r.clear()
                            r.update(keep)
                            raise
                    return dict(r)
            if len(self._items) >= MAX_RULES:
                raise GatewayError("Забагато сталих дозволів. Відкличте зайві в налаштуваннях.")
            self._items.append({"key": rule["key"], "title": rule["title"], "target": rule["target"],
                                "by": by, "created": self._now(), **({"until": until} if until else {})})
            try:
                self._save()
            except OSError:               # не записалось — не діє: дозвіл, якого немає на диску, зник би з перезапуском
                self._items.pop()
                raise
            return dict(self._items[-1])

    def remove(self, key: str) -> dict:
        with self._lock:
            for r in self._items:
                if r["key"] == key:
                    at = self._items.index(r)
                    self._items.remove(r)
                    try:
                        self._save()
                    except OSError:       # не записалось — відкликання не відбулось: інакше дозвіл повернувся б із перезапуском
                        self._items.insert(at, r)
                        raise
                    return r
        raise KeyError(key)


def _str(args: dict, key: str, limit: int = 200) -> str:
    v = args.get(key)
    if not isinstance(v, str) or not v.strip() or len(v) > limit:
        raise GatewayError(f"Параметр «{key}»: потрібен непорожній рядок.")
    return v.strip()


def _bool(args: dict, key: str) -> bool:
    if not isinstance(args.get(key), bool):
        raise GatewayError(f"Параметр «{key}»: потрібно true або false.")
    return args[key]


# Каталог інструментів: опис для агента й схема параметрів. Рівень ризику виклику рахує _plan().
TOOLS: dict[str, dict] = {
    "state": {"read": True, "description": "Загальний стан дому й системи: групи перевірок, проблеми, Mute, запити, що чекають схвалення.",
              "params": {}},
    "checks_list": {"read": True, "description": "Перевірки вартового: назва, чи ввімкнена, останній результат.", "params": {}},
    "actions_list": {"read": True, "description": "Дії, які можна виконати через action_run, з рівнем ризику кожної.", "params": {}},
    "jobs_list": {"read": True, "description": "Завдання за розкладом і пастки: стан, розклад, пауза, рівень ризику.", "params": {}},
    "job_log": {"read": True, "description": "Останні рядки журналу завдання.",
                "params": {"id": "string", "lines": "integer?"}},
    "journal": {"read": True, "description": "Журнал дій: хто, що, коли, з яким результатом. ok: true — виконано, false — не вдалося, null — невідомо (ядро перезапустилось під час дії): перевірте стан, перш ніж повторювати.", "params": {"limit": "integer?"}},
    "agents_list": {"read": True, "description": "Сесії агентів у Mozok: назва, провайдер, чи жива, чи зайнята.", "params": {}},
    "approval_status": {"read": True, "description": "Стан запиту на схвалення за його id: pending, approved (дозволено, саме виконується), done, failed, denied, expired, unknown (ядро перезапустилось під час дії: невідомо, чи вона виконалась, — перевірте стан, не повторюйте наосліп).",
                        "params": {"id": "string"}},
    "action_run": {"description": "Виконати дію з реєстру (id з actions_list). safe — одразу; confirm — запит на схвалення власнику.",
                   "params": {"id": "string", "params": "object?"}},
    "job_run": {"description": "Запустити завдання зараз (id з jobs_list). Рівень ризику — як у завдання.",
                "params": {"id": "string"}},
    "job_pause": {"description": "Поставити завдання на паузу або зняти з неї. Пауза завжди потребує схвалення.",
                  "params": {"id": "string", "paused": "boolean"}},
    "notifications_mute": {"description": "Mute сповіщень: minutes = N хвилин (1…10080), 0 — до скасування, null — зняти. "
                                          "Вмикання потребує схвалення, зняття — ні.",
                           "params": {"minutes": "number|null"}},
    "check_set": {"description": "Увімкнути перевірку вартового або поставити її на паузу (пауза потребує схвалення).",
                  "params": {"id": "string", "enabled": "boolean"}},
    "agent_send": {"description": "Написати в сесію агента в Mozok (id з agents_list): текст набирається в її термінал і "
                                  "надсилається. Завжди потребує схвалення.",
                   "params": {"session": "string", "text": "string"}},
}
TOOLS.update(data_mod.GATEWAY_TOOLS)      # AH-172: модель будинку, колектор, база — каталог і логіка в data.py
TOOLS["guide"] = {"read": True, "description": "Довідник: як вести цей дім через Mozok — автоматизації, діагностика, Zigbee, оновлення, безпека. Без topic — "
                                               "перелік тем. Читайте тему до першої дії в ній.", "params": {"topic": "string?"}}
TOOLS["dry_run"] = {"read": True, "description": "Що сталося б: перевірити виклик іншого інструмента, нічого не виконуючи й не турбуючи власника. tool — назва "
                                                 "інструмента, args — його параметри. Відповідь: пройшов би він межі Mozok, чи питав би власника (ask) чи виконався одразу (run), і наслідки за чинним станом.",
                    "params": {"tool": "string", "args": "object?"}}
TOOLS.update(ha_mod.MCP_TOOLS)            # AH-184: стани, історія, автоматизації — логіка й межі в ha_tools.py
TOOLS.update(eyes_mod.MCP_TOOLS)          # AH-230: кадр камери, дашборд, вікно Mozok — eyes.py
TOOLS.update(net_mod.TOOLS)              # AH-181: мережа дому — логіка й межі в network.py
TOOLS.update(setup_mod.MCP_TOOLS)         # AH-183: майстер першого запуску — onboarding.py
TOOLS.update(adapt_mod.MCP_TOOLS)         # AH-197: шар адаптації — межі в adapt.py
TOOLS.update(ops_mod.MCP_TOOLS)           # AH-171: оновлення й перезапуски під наглядом — каталог і логіка в ha_ops.py


def _ops_call(fn, *a):
    """Виклик у ha_ops.py: його відмови мають дійти до агента звичайним текстом."""
    try:
        return fn(*a)
    except ops_mod.OpsError as e:
        raise GatewayError(str(e)) from None


def _data_call(fn, *a):
    """Виклик у data.py: його відмови мають дійти до агента звичайним текстом."""
    try:
        return fn(*a)
    except data_mod.DataError as e:
        raise GatewayError(str(e)) from e


def _ha_call(fn, *a):
    """Виклик у ha_tools.py: його відмови мають дійти до агента звичайним текстом."""
    try:
        return fn(*a)
    except ha_mod.HaToolError as e:
        raise GatewayError(str(e)) from None


def _eyes_call(fn, *a):
    """Виклик в eyes.py: його відмови мають дійти до агента звичайним текстом."""
    try:
        return fn(*a)
    except eyes_mod.EyesError as e:
        raise GatewayError(str(e)) from None


def _net_call(fn, *a):
    """Виклик у network.py: його відмови мають дійти до агента звичайним текстом."""
    try:
        return fn(*a)
    except (net_mod.NetError, net_mod.RouterError) as e:
        raise GatewayError(str(e)) from None


def _setup_call(fn, *a):
    try:
        return fn(*a)
    except setup_mod.ERRORS as e:
        raise GatewayError(str(e)) from None


def _adapt_call(fn, *a):
    try:
        return fn(*a)
    except (adapt_mod.AdaptError, ha_mod.HaToolError) as e:
        raise GatewayError(str(e)) from None


class AgentGateway:
    def __init__(self, facade, log, approvals: Approvals | None = None, rules: Rules | None = None):
        self.facade = facade
        self.log = log
        self.approvals = approvals or Approvals()
        self.rules = rules or Rules()
        for action, ok, text in getattr(self.rules, "notes", ()):      # печатка сталих дозволів (AH-287)
            if not ok:
                self.log.error("сталі дозволи агентів: файл змінено не через Mozok — жоден із них не діє")
            try:
                self.facade.journal.add("ядро", action, ok, text)
            except Exception as e:                # noqa: BLE001
                self.log.warning("сталі дозволи: рядок журналу не записано: %r", e)
        if hasattr(self.rules, "notes"):
            self.rules.notes = []
        for r in getattr(self.approvals, "interrupted", ()):     # що застав перезапуск ядра — у журнал, і чесно: «не розпочато» чи «невідомо»
            try:
                self.facade.journal.add("ядро", "mcp.interrupted", None if r["state"] == "unknown" else False,
                                        f"Запит {r['actor']}: {r['title']} — {r['target']}. {r['result']}")
            except Exception as e:                # noqa: BLE001
                self.log.warning("схвалення: запис про перерваний запит не потрапив у журнал: %r", e)
        if hasattr(self.approvals, "interrupted"):
            self.approvals.interrupted = []

    @staticmethod
    def _rule(tool: str, clean: dict, title: str, target: str) -> dict | None:
        """Сталий дозвіл, який можна дати на цей виклик. «Написати в сесію» його не має: текст щоразу
        інший, а це рівнозначно повному керуванню сесією."""
        if tool in data_mod.GATEWAY_TOOLS:
            return data_mod.gateway_rule(tool, clean, title, target)
        if tool in ha_mod.MCP_TOOLS:
            return ha_mod.mcp_rule(tool, clean, title, target)
        if tool in net_mod.TOOLS:
            return net_mod.rule(tool, clean, title, target)
        if tool in eyes_mod.MCP_TOOLS:
            return eyes_mod.mcp_rule(tool, clean, title, target)
        if tool in ("action_run", "job_run"):
            return {"key": f"{tool}:{clean['id']}", "title": title, "target": target}
        if tool == "job_pause" and clean["paused"]:
            return {"key": f"job_pause:{clean['id']}", "title": title, "target": target}
        if tool == "check_set" and not clean["enabled"]:
            return {"key": f"check_pause:{clean['id']}", "title": title, "target": target}
        if tool == "notifications_mute":
            return {"key": "notifications_mute", "title": title, "target": "на будь-який час"}
        return None

    # ---- каталог ----
    def tools(self) -> list[dict]:
        return [{"name": n, "description": t["description"], "params": t["params"], "read_only": bool(t.get("read"))}
                for n, t in TOOLS.items()]

    # ---- що саме просять: назва, ціль, пояснення, рівень ризику ----
    def _action(self, aid: str) -> dict:
        a = next((a for a in self.facade.actions.list() if a["id"] == aid), None)
        if a is None:
            raise GatewayError(f"Дії «{aid}» немає. Перелік — actions_list.")
        return a

    def _job(self, jid: str) -> dict:
        j = next((j for j in self.facade.jobs.list() if j["id"] == jid), None)
        if j is None:
            raise GatewayError(f"Завдання «{jid}» немає. Перелік — jobs_list.")
        return j

    def _session(self, sid: str) -> dict:
        s = next((s for s in self.facade.agents.describe()["sessions"] if s["id"] == sid), None)
        if s is None:
            raise GatewayError(f"Сесії «{sid}» немає. Перелік — agents_list.")
        return s

    def _plan(self, tool: str, args: dict) -> tuple[dict, str, str, str, str]:
        """Перевірити параметри й повернути (чисті параметри, risk, назва, ціль, пояснення)."""
        if tool in data_mod.GATEWAY_TOOLS:
            return _data_call(data_mod.gateway_plan, self.facade, tool, args)
        if tool == "action_run":
            a = self._action(_str(args, "id"))
            params = args.get("params") or {}
            if not isinstance(params, dict):
                raise GatewayError("Параметр «params»: потрібен об'єкт.")
            return {"id": a["id"], "params": params}, a["risk"], a["title"], a.get("target") or a["id"], a["summary"]
        if tool == "job_run":
            j = self._job(_str(args, "id"))
            return {"id": j["id"]}, j["risk"], "Запустити завдання", j["title"], j.get("summary") or "Завдання запуститься зараз, поза розкладом."
        if tool == "job_pause":
            j, paused = self._job(_str(args, "id")), _bool(args, "paused")
            risk = "dangerous" if j["risk"] == "dangerous" else "confirm" if paused else j["risk"]
            return ({"id": j["id"], "paused": paused}, risk, "Поставити завдання на паузу" if paused else "Зняти завдання з паузи",
                    j["title"], "Завдання не запускатиметься за розкладом, доки його не ввімкнуть." if paused
                    else "Завдання знову запускатиметься за розкладом.")
        if tool == "notifications_mute":
            m = args.get("minutes")
            if m is not None and (isinstance(m, bool) or not isinstance(m, (int, float)) or not 0 <= m <= 10080):
                raise GatewayError("Параметр «minutes»: null, 0 або 1…10080.")
            if m is None:
                return {"minutes": None}, "safe", "Зняти Mute сповіщень", "сповіщення", "Сповіщення знову надходитимуть."
            return ({"minutes": m}, "confirm", "Вимкнути сповіщення", "до скасування" if m == 0 else f"на {int(m)} хв",
                    "Пуші про проблеми в домі не надходитимуть увесь цей час.")
        if tool == "check_set":
            cid, enabled = _str(args, "id"), _bool(args, "enabled")
            try:
                title = self.facade.checks.get(cid).title
            except KeyError:
                raise GatewayError(f"Перевірки «{cid}» немає. Перелік — checks_list.") from None
            return ({"id": cid, "enabled": enabled}, "safe" if enabled else "confirm",
                    "Увімкнути перевірку" if enabled else "Поставити перевірку на паузу", title,
                    "Вартовий знову стежитиме за цим." if enabled else "Вартовий перестане стежити за цим і не повідомить про проблему.")
        if tool == "agent_send":
            s = self._session(_str(args, "session"))
            text = args.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
                raise GatewayError(f"Параметр «text»: непорожній рядок до {MAX_TEXT} символів.")
            text = re.sub(r"[\x00-\x1f\x7f]+", " ", text).strip()      # жодних керівних символів у термінал
            if not s.get("alive"):
                raise GatewayError(f"Сесія «{s['title']}» зараз не запущена.")
            return ({"session": s["id"], "text": text}, "confirm", "Написати в сесію агента", s["title"],
                    "У термінал сесії буде набрано й надіслано текст: «" + text + "»")      # повністю: власник бачить усе, що дозволяє
        if tool in ops_mod.MCP_TOOLS:
            return _ops_call(ops_mod.mcp_plan, self.facade, tool, args)
        if tool in ha_mod.MCP_TOOLS:
            return _ha_call(ha_mod.mcp_plan, self.facade, tool, args)
        if tool in net_mod.TOOLS:
            return _net_call(self.facade.network.plan, tool, args)
        if tool in eyes_mod.MCP_TOOLS:
            return _eyes_call(eyes_mod.mcp_plan, self.facade, tool, args)
        if tool in setup_mod.MCP_TOOLS:
            return _setup_call(setup_mod.mcp_plan, self.facade, tool, args)
        if tool in adapt_mod.MCP_TOOLS:
            return _adapt_call(adapt_mod.mcp_plan, self.facade, tool, args)
        raise GatewayError(f"Інструмента «{tool}» немає.")

    # ---- виконання ----
    _last_fail: tuple | None = None

    def _perform(self, tool: str, args: dict, actor: str, title: str, target: str, rid: str = "") -> str:
        """Виконати; невдачу, про яку сам виконавець у журнал не написав, записати (AH-238, AH-298): дія за сталим
        дозволом чи безпечна картки не має, і без цього рядка власник про її відмову не дізнався б."""
        origin, token = ORIGIN.get(), None
        if origin is None:
            origin = {}
            token = ORIGIN.set(origin)
        before = len(origin.get("rows") or [])
        try:
            if rid:                      # «почато» — на диск до дії: після збою буде видно, що вона могла виконатись
                self.approvals.begin(rid)
            out = self._execute(tool, args, actor)
            self._last_fail = None       # між двома однаковими невдачами було виконання: друга вже не «поспіль»
            return out
        except Exception as e:           # noqa: BLE001
            if not any(ok is False and not a.startswith("mcp.") for a, ok in (origin.get("rows") or [])[before:]):
                self._failed(actor, tool, title, target, (str(e) or repr(e))[:MAX_FAIL], rid or origin.get("approval"))
            raise
        finally:
            if token is not None:
                ORIGIN.reset(token)

    def _failed(self, actor: str, tool: str, title: str, target: str, err: str, asked) -> None:
        """Рядок про невдачу. Агент, що повторює ту саму відмову по колу, не має витіснити з журналу решту: однакова
        поспіль без картки — один рядок на FAIL_AGAIN секунд. Зайнятий журнал не ховає справжньої причини."""
        same, now = (actor, (ORIGIN.get() or {}).get("chat"), tool, title, target, err), time.time()
        if not asked and self._last_fail and self._last_fail[0] == same and 0 <= now - self._last_fail[1] < FAIL_AGAIN:
            return
        try:
            self.facade.journal.add(actor, "failed." + tool, False, f"{title} — {target}: {err}", {"title": title, "target": target, "error": err})
            self._last_fail = (same, now)
        except Exception as e:           # noqa: BLE001
            self.log.warning("невдача %s від %s у журнал не записалась: %r", tool, actor, e)

    def _execute(self, tool: str, args: dict, actor: str) -> str:
        f = self.facade
        if tool in data_mod.GATEWAY_TOOLS:
            return _data_call(data_mod.gateway_execute, f, tool, args, actor)
        if tool == "action_run":
            if self._action(args["id"])["risk"] == "dangerous":   # стала небезпечною, поки запит чекав на власника
                raise GatewayError("Відколи запит створено, дія стала небезпечною: її виконує лише власник у вікні застосунку.")
            rec = f.actions.run(args["id"], actor, args["params"], confirmed=True)
            if not rec["ok"]:
                raise GatewayError(rec["result"])
            return rec["result"]
        if tool == "job_run":
            j = self._job(args["id"])
            if j["risk"] == "dangerous":
                raise GatewayError("Це завдання запускається лише вручну на самому комп'ютері.")
            text = f.jobs.run_now(args["id"])
            f.journal.add(actor, "jobs.run", True, f"Запущено завдання «{j['title']}»")
            return text
        if tool == "job_pause":
            j = self._job(args["id"])
            if j["risk"] == "dangerous":                          # стало небезпечним, поки запит чекав на власника
                raise GatewayError("Відколи запит створено, завдання стало небезпечним: ним керує лише власник у вікні застосунку.")
            f.jobs.set_paused(args["id"], args["paused"])
            text = f"Завдання «{j['title']}» " + ("поставлено на паузу" if args["paused"] else "увімкнено")
            f.journal.add(actor, "jobs.pause", True, text)
            return text
        if tool == "notifications_mute":
            m = args["minutes"]
            f.set_mute(m)
            text = "Mute знято" if m is None else "Mute до скасування" if m == 0 else f"Mute на {int(m)} хв"
            f.journal.add(actor, "notifications.mute", True, text)
            return text
        if tool == "check_set":
            title = f.checks.get(args["id"]).title
            f.checks.set_enabled(args["id"], args["enabled"])
            text = f"Перевірку «{title}» " + ("увімкнено" if args["enabled"] else "поставлено на паузу")
            f.journal.add(actor, "checks.pause", True, text)
            if args["enabled"]:
                f.run_engine_now("watchdog")
            return text
        if tool == "agent_send":
            s = self._session(args["session"])
            f.agents._call(f"/sessions/{s['id']}/input", {"data": args["text"]})
            time.sleep(0.4)
            f.agents._call(f"/sessions/{s['id']}/input", {"data": "\r"})
            text = f"Надіслано в сесію «{s['title']}»"
            f.journal.add(actor, "agents.send", True, text, {"chars": len(args["text"])})
            return text
        if tool in ops_mod.MCP_TOOLS:
            return _ops_call(ops_mod.mcp_execute, f, tool, args, actor)
        if tool in ha_mod.MCP_TOOLS:
            return _ha_call(ha_mod.mcp_execute, f, tool, args, actor)
        if tool in net_mod.TOOLS:
            return _net_call(f.network.execute, tool, args, actor)
        if tool in eyes_mod.MCP_TOOLS:
            return _eyes_call(eyes_mod.mcp_execute, f, tool, args, actor)
        if tool in setup_mod.MCP_TOOLS:
            return _setup_call(setup_mod.mcp_execute, f, tool, args, actor)
        if tool in adapt_mod.MCP_TOOLS:
            return _adapt_call(adapt_mod.mcp_execute, f, tool, args, actor)
        raise GatewayError(f"Інструмента «{tool}» немає.")

    def _read(self, tool: str, args: dict):
        f = self.facade
        if tool in data_mod.GATEWAY_TOOLS:
            return _data_call(data_mod.gateway_read, f, tool, args)
        if tool == "state":
            # Вхідна скринька — для власника: у ній назви розмов, дані інструментів і слова інших агентів (AH-209).
            return {k: v for k, v in state_mod.build(f).items() if k != "inbox"}
        if tool == "checks_list":
            res = (f.telemetry().get("watchdog") or {}).get("checks") or {}
            return {"checks": [dict(c.public(), enabled=f.checks.enabled(c.id), last=res.get(c.id)) for c in f.checks.all()]}
        if tool == "actions_list":
            return {"actions": f.actions.list()}
        if tool == "jobs_list":
            return {"jobs": f.jobs.list()}
        if tool == "job_log":
            lines = args.get("lines", 100)
            if isinstance(lines, bool) or not isinstance(lines, int):
                raise GatewayError("Параметр «lines»: ціле число.")
            try:
                return {"log": f.jobs.log_tail(_str(args, "id"), max(1, min(lines, 500)))}
            except KeyError:
                raise GatewayError("Такого завдання немає. Перелік — jobs_list.") from None
        if tool == "journal":
            limit = args.get("limit", 50)
            if isinstance(limit, bool) or not isinstance(limit, int):
                raise GatewayError("Параметр «limit»: ціле число.")
            return {"entries": f.journal.tail(max(1, min(limit, 200)))}
        if tool == "agents_list":
            out = []
            for s in f.agents.describe()["sessions"]:
                st = s.get("status") or {}
                out.append({"id": s["id"], "title": s["title"], "provider": s["provider"], "alive": bool(s.get("alive")),
                            "working": bool(st.get("working")), "model": (st.get("model") or {}).get("name")})
            return {"sessions": out}
        if tool == "approval_status":
            try:
                return self._public(self.approvals.get(_str(args, "id")))
            except KeyError:
                raise GatewayError("Такого запиту немає (старі записи прибираються).") from None
        if tool in ops_mod.MCP_TOOLS:
            return _ops_call(ops_mod.mcp_read, f, tool, args)
        if tool in ha_mod.MCP_TOOLS:
            return _ha_call(ha_mod.mcp_read, f, tool, args)
        if tool in net_mod.TOOLS:
            return _net_call(f.network.read, tool, args)
        if tool in setup_mod.MCP_TOOLS:
            return _setup_call(setup_mod.mcp_read, f, tool, args)
        if tool in adapt_mod.MCP_TOOLS:
            return _adapt_call(adapt_mod.mcp_read, f, tool, args)
        if tool == "guide":
            try:
                return skills_mod.guide(_str(args, "topic", 64) if args.get("topic") else None)
            except skills_mod.SkillError as e:
                raise GatewayError(str(e)) from None
        raise GatewayError(f"Інструмента «{tool}» немає.")

    @staticmethod
    def _public(r: dict) -> dict:
        return {"approval_id": r["id"], "status": r["state"], "title": r["title"], "target": r["target"],
                "expires_in_sec": max(0, int(r["expires"] - time.time())) if r["state"] == "pending" else 0,
                "ok": r["ok"], "result": r["result"]}

    # ---- вхід від агента ----
    def call(self, tool: str, args, actor: str, errand: bool = False, role: str = "") -> dict:
        """errand — виклик із розмови доручення (AH-244): власника поруч немає, тому сталий чи тимчасовий дозвіл діє
        лише той, який він окремо позначив для доручень; решта стає запитом, як і без дозволу."""
        if tool not in TOOLS:
            raise GatewayError(f"Інструмента «{tool}» немає.")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise GatewayError("Параметри: потрібен об'єкт.")
        extra = set(args) - set(TOOLS[tool]["params"])
        if extra:
            raise GatewayError("Зайві параметри: " + ", ".join(sorted(extra)))
        why = roles_mod.tool_refusal(role, tool, bool(TOOLS[tool].get("read")), args)
        if why:                              # роль лише звужує (AH-235): сталий дозвіл її не обходить
            raise GatewayError(why)
        if tool == "dry_run":
            return {"status": "ok", "result": self._dry(args, errand, role)}
        if TOOLS[tool].get("read"):
            return {"status": "ok", "result": self._read(tool, args)}
        clean, risk, title, target, summary = self._plan(tool, args)
        if risk == "dangerous":
            self.facade.journal.add(actor, "mcp." + tool, False, f"Відмовлено: «{title}» ({target}) — лише з вікна застосунку")
            raise GatewayError("Ця дія небезпечна й агентам недоступна: її виконує лише власник у вікні застосунку.")
        if risk == "safe" and roles_mod.asks_always(role):      # про кожну зміну — то про кожну
            risk = "confirm"
        if risk == "safe":
            try:
                return {"status": "ok", "result": self._perform(tool, clean, actor, title, target)}
            except (ActionError, GatewayError) as e:
                raise GatewayError(str(e)) from e
            except Exception as e:       # noqa: BLE001 — текст помилки завдання/хоста має дійти до агента
                raise GatewayError(str(e) or repr(e)) from e
        rule = None if roles_mod.asks_always(role) else self._rule(tool, clean, title, target)
        if rule and self.rules.has(rule["key"], errand):  # власник дозволив цю дію: назавжди або на час
            try:
                result = self._perform(tool, clean, f"{actor} ({'тимчасовий' if self.rules.temporary(rule['key']) else 'сталий'} дозвіл)", title, target)
            except Exception as e:       # noqa: BLE001
                raise GatewayError(str(e) or repr(e)) from e
            return {"status": "ok", "result": result}
        rec, new = self.approvals.request(actor, tool, clean, title, target, summary, risk, rule)
        if new:
            self.facade.journal.add(actor, "mcp.request", True, f"Запит на схвалення: {title} — {target}")
            self._notify(rec)                # запит уже діє, і власник може вирішити одразу: наслідки лише доповнюють його (AH-232)
            rec = self.approvals.describe(rec["id"], self._effects(tool, clean)) or rec
            if getattr(self.facade, "tg_approve", None) is not None:
                self.facade.tg_approve.wake()
        return dict(self._public(rec), status="approval_required",
                    hint="Власник має дозволити це в Mozok. Стан — approval_status або approval_wait з цим approval_id. "
                         "Не повторюйте запит і не шукайте обхідних шляхів.")

    def _effects(self, tool: str, clean: dict) -> list[str]:
        try:
            return foresee.effects(self.facade, tool, clean)
        except Exception as e:           # noqa: BLE001 — пояснення не має завадити запитові
            self.log.info("наслідки %s не пораховано: %r", tool, e)
            return []

    def _dry(self, args: dict, errand: bool, role: str = "") -> dict:
        """«Що сталося б» (AH-232): ті самі перевірки, що й у справжньому виклику, без виконання й без запиту."""
        tool, inner = _str(args, "tool", 80), args.get("args")
        tool = tool.removeprefix("mozok_")
        if tool not in TOOLS:
            raise GatewayError(f"Інструмента «{tool}» немає.")
        why = roles_mod.tool_refusal(role, tool, bool(TOOLS[tool].get("read")))
        if why:
            raise GatewayError(why)
        if TOOLS[tool].get("read"):
            raise GatewayError(f"«{tool}» лише читає: викличте його, перевіряти наперед нічого.")
        if inner is not None and not isinstance(inner, dict):
            raise GatewayError("Параметр «args»: потрібен об'єкт.")
        inner = inner or {}
        extra = set(inner) - set(TOOLS[tool]["params"])
        if extra:
            raise GatewayError("Зайві параметри: " + ", ".join(sorted(extra)))
        clean, risk, title, target, summary = self._plan(tool, inner)
        if risk == "safe" and roles_mod.asks_always(role):
            risk = "confirm"
        rule = self._rule(tool, clean, title, target) if risk == "confirm" and not roles_mod.asks_always(role) else None
        would = "refuse" if risk == "dangerous" else "run" if risk == "safe" or rule and self.rules.has(rule["key"], errand) else "ask"
        return {"would": would, "title": title, "target": target, "summary": summary, "effects": [] if risk == "dangerous" else self._effects(tool, clean),
                "note": "Нічого не виконано." + (" Ця дія агентам недоступна: її виконує лише власник у вікні застосунку." if would == "refuse" else "")}

    def notify_lost(self, rec: dict) -> None:
        self._notify(rec, lost=True)

    def _notify(self, rec: dict, lost: bool = False) -> None:
        """За налаштуванням approvals.telegram — коротке повідомлення в Telegram (типово вимкнено)."""
        try:
            buttons = getattr(self.facade, "tg_approve", None)      # AH-170: той самий запит уже йде з кнопками
            if buttons is not None and buttons.on:
                if buttons.healthy and not lost:
                    return
                buttons.told.add(rec["id"])  # чат із кнопками не відповідає: кажемо звичайним шляхом, але по разу
            if self.facade.config.get("approvals.telegram", False):
                self.facade.telegram.send(f"Mozok: {rec['actor']} просить дозволу — {rec['title']}: {rec['target']}. "
                                          "Відкрийте Mozok, щоб дозволити або відхилити.")
        except Exception as e:           # noqa: BLE001 — сповіщення не має ламати запит
            self.log.warning("схвалення: сповіщення в Telegram не пішло: %r", e)

    # ---- рішення власника ----
    def decide(self, rid: str, approve: bool, by: str, always: bool = False, minutes: int | None = None) -> dict:
        """`always` — дозволити й більше не питати про цю дію; `minutes` — дозволити й не питати цей час (AH-240).
        Разом їх не дають: запит «на годину», який загубив хвилини, не має стати сталим дозволом."""
        if minutes is not None and (always or isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= MAX_RULE_MINUTES):
            raise GatewayError(f"Тимчасовий дозвіл: від 1 до {MAX_RULE_MINUTES} хвилин, і не разом із «завжди».")
        keep = always or minutes is not None
        if keep:
            if not approve:
                raise GatewayError("«Завжди» й «на час» можна лише разом із дозволом.")
            rule = self.approvals.get(rid).get("rule")
            if not rule:
                raise GatewayError("На цю дію сталого дозволу немає: її дозволяють щоразу.")
        rec = self.approvals.decide(rid, approve, by)
        granted = None
        if not approve:
            self.facade.journal.add(by, "mcp.deny", True, f"Відхилено запит {rec['actor']}: {rec['title']} — {rec['target']}")
            return rec
        try:
            self.facade.journal.add(by, "mcp.approve", True, f"Дозволено запит {rec['actor']}: {rec['title']} — {rec['target']}")
        except Exception as e:           # noqa: BLE001 — рішення вже записано: дія без рядка журналу краща за запит, що завис
            self.log.warning("схвалення %s: рядок журналу не записано: %r", rid, e)
        try:
            # Виконується рівно те, що лежить у записі: параметри зафіксовано в момент запиту.
            # Клас ризику дій і завдань та захист пристроїв HA виконавець звіряє ще раз, уже на зараз (_execute).
            ok, result = True, self._perform(rec["tool"], rec["args"], f"{rec['actor']} (дозволив {by})", rec["title"], rec["target"], rid)
        except Exception as e:           # noqa: BLE001
            ok, result = False, str(e) or repr(e)
            self.log.warning("схвалення %s: виконання не вдалося: %s", rid, result)
        if keep and not ok:              # власник просив не питати далі, але дія не виконалась: кажемо, що не запам'ятали
            result += " Дозвіл наперед не збережено: дія не виконалась."
        if keep and ok:                  # дозвіл наперед — лише на те, що справді виконалось: відмовлена дія правилом не стає
            try:
                granted = self.rules.add(rule, by, minutes)
            except Exception as e:       # noqa: BLE001 — правил забагато чи файл зайнятий: дія вже виконана, запит має завершитись
                self.log.warning("дозвіл для %s не збережено: %s", rule["key"], e)
                self.facade.journal.add(by, "mcp.rule", False, f"Дозвіл наперед не збережено (дію виконано): {rule['title']} — {rule['target']}. Дайте його ще раз наступного разу.")
            if granted and ("until" in granted) == (minutes is not None):
                self.facade.journal.add(by, "mcp.rule", True, (f"Дозвіл агентам на {minutes} хв" if minutes else "Сталий дозвіл агентам")
                                        + f": {rule['title']} — {rule['target']}")
        out = self.approvals.finish(rid, ok, result)
        if granted:                      # що саме запам'ятано — вікно показує це, а не те, що просило
            out["granted"] = {"until": granted["until"]} if "until" in granted else {"always": True}
        return out

    def accept_rules(self, by: str) -> None:
        """Власник прочитав, що файл дозволів змінено не через Mozok, і лишає перелік порожнім."""
        self.rules.accept()
        self.facade.journal.add(by, "mcp.rules.unsigned", True, "Сталі дозволи агентів, змінені не через Mozok, переглянуто: перелік почато заново")

    def revoke(self, key: str, by: str) -> dict:
        r = self.rules.remove(key)
        self.facade.journal.add(by, "mcp.rule", True, f"Відкликано {'тимчасовий' if 'until' in r else 'сталий'} дозвіл агентам: {r['title']} — {r['target']}")
        return r

    def rule_errands(self, key: str, on: bool, by: str) -> dict:
        r = self.rules.set_errands(key, on)
        self.facade.journal.add(by, "mcp.rule", True, ("Дозвіл агентам тепер діє й у дорученнях" if on else "Дозвіл агентам у дорученнях більше не діє")
                                + f": {r['title']} — {r['target']}")
        return r

    def describe(self) -> dict:
        return {"pending": self.approvals.pending(), "recent": self.approvals.recent(), "rules": self.rules.list(),
                "rules_changed": bool(getattr(self.rules, "changed", False))}      # файл дозволів змінено не через Mozok: жоден не діє

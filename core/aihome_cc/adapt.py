"""Шар адаптації (AH-197): чим цей Mozok відрізняється від стандартного — і як повернутись.

Три шари: ядро (код) → стандарт (config.yaml і типове) → адаптація. Агент працює лише з третім, лише запитом із
«було → стане» і лише в розділах SECTIONS. Усього іншого — прав, рівнів ризику, токенів, доступу з мережі, оновлень,
захищеного, базових перевірок, копій — тут немає за побудовою: шар не зливається з налаштуваннями, його читають рівно три
місця (пульс дому, порядок карток, власні перевірки). Прибрати розділ чи весь шар = стандарт.

Запобіжники: перевірка за схемою і за справжніми сутностями дому; пробне завантаження до запису; знімок перед кожною зміною;
печатка (зміни не через Mozok не діють); три невдалі старти ядра поспіль вимикають шар самі («стандартний режим»).
Сховати проблему не можна: картка з проблемою показується завжди (вікно), а власні перевірки лише додаються до базових.
"""
from __future__ import annotations
import copy
import datetime
import json
import os
import pathlib
import re
import secrets
import threading
import time

from . import ha_tools as ht, paths
from .checks import GROUPS, Check
from .device_health import _clip

SEAL = "adapt"
_STATE = paths.STATE / "adapt.json"
_BOOT = paths.STATE / "adapt_boot.json"
WAS = "Було → стане:\n"
KEEP = 20                      # знімків
MAX_CHECKS = 20
LAYER = "own:layer"           # проблема самого шару: його вимкнено не людиною
RHYTHM = "Перевіряється з кожним обходом вартового, типово раз на 15 хвилин."
BAD_STARTS, STEADY = 3, 60     # стільки стартів поспіль, що не прожили STEADY секунд, — шар підозрюваний
GROUP, PREFIX = "own", "own:"
SECTIONS = {"vitals": "Показники на «Огляді»", "overview": "Порядок карток", "checks": "Власні перевірки"}
POWER = {"load": "споживання", "grid": "мережа", "solar": "сонце", "battery_soc": "батарея дому, рівень", "battery_power": "батарея дому, потужність"}
CAR = {"level": "авто, рівень", "charging": "авто, заряджання"}
CARDS = (*GROUPS, "jobs", "agents", "data", "core")
WHEN = {"above": "вище за", "below": "нижче за", "is": "дорівнює", "unavailable": "недоступно"}
CHANGED = "Адаптацію змінено не через Mozok: вона не діє, Mozok працює стандартно."
NO_VAULT = "Сховище облікових даних Windows не відповідає, тож адаптацію не перевірити: поки вона не діє. Mozok спробує ще раз сам."
AUTO = "Ядро кілька разів поспіль не втрималось після старту, тому адаптацію вимкнено. Увімкніть її знову, коли перевірите причину."
_ENTITY = re.compile(r"^[a-z_]+\.[a-z0-9_]{1,200}$")
_ID = re.compile(r"^[a-z0-9_]{1,40}$")


class AdaptError(Exception):
    """Текст для людини й агента."""


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) < 1e9


class Adapt:
    def __init__(self, facade, log, seal=None, state: pathlib.Path = _STATE, boot: pathlib.Path = _BOOT, now=time.time, timer: bool = True):
        self.facade, self.log, self.seal, self._file, self._boot, self._now = facade, log, seal, state, boot, now
        self._lock = threading.RLock()
        self._unsure = False                     # файла немає, а сховище мовчить: чи його не стерли, спитаємо згодом (AH-332)
        self.changed = ""                        # "" | "bad" — змінено не через Mozok | "off" — сховище паролів мовчить
        self._try = threading.local()            # шар-кандидат: пробне завантаження бачить лише свій потік
        self._d = self._load()
        self._since: dict[str, float] = {}       # власна перевірка → відколи умова справджується
        self._bad: dict[str, str] = {}           # що каже зараз; без відповіді сутності лишається останнє відоме
        self._gone: set[str] = set()             # перевірки, чиєї сутності в Home Assistant більше немає
        self._miss: set[str] = set()             # не знайдено вперше: після перезапуску дому сутність може з'явитись пізніше
        self._seen: set[str] = set()             # про які щось відомо; решта — «ще не перевірено»
        self._told: dict[str, str] = {}          # за якою умовою проблему сказано востаннє; "" — умову відтоді змінено
        self._retired: set[str] = set()          # ключі, які останній обхід наказав зняти тихо: це не «відновлено»
        self._auto = False                       # шар вимкнуло саме ядро, а записати це не вдалося
        self.forced = os.environ.get("MOZOK_STANDARD") == "1"
        if self.changed:
            self._note("ядро", "adapt.standard", self._trouble())
        self._count_start()
        if timer:
            self._timer(STEADY)

    def _timer(self, sec: float) -> None:
        t = threading.Timer(sec, self._lived)
        t.daemon = True
        t.start()

    def _lived(self) -> None:
        """Хвилина минула — але вдалий старт лише той, у якому головний цикл крутиться: завислу програму оболонка вб'є."""
        if getattr(self.facade, "alive_age", lambda: 0)() < 20:
            self.steady()
        else:
            self._timer(15)

    def _note(self, actor: str, action: str, text: str) -> None:
        try:
            self.facade.journal.add(actor, action, True, text)
        except Exception as e:                   # noqa: BLE001 — зміна вже записана: казати «не вдалося» було б неправдою
            self.log.warning("адаптація: рядок журналу не записано: %r", e)

    def _trouble(self) -> str:
        return {"bad": CHANGED, "off": NO_VAULT}.get(self.changed) or (AUTO if self._auto or self._d["standard"] and self._d["reason"] else "")

    # ---- сховище ----
    @staticmethod
    def _empty() -> dict:
        return {"rev": 0, "layer": {}, "meta": {}, "snaps": [], "standard": False, "reason": ""}

    def _load(self) -> dict:
        self._unsure = False
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            gone = self.seal.missing(SEAL) if self.seal is not None else False
            self._unsure, self.changed = gone is None, "bad" if gone else ""
            return self._empty()
        except (OSError, ValueError):
            raw = None
        ok = isinstance(raw, dict) and all(isinstance(raw.get(k), t) for k, t in (("rev", int), ("layer", dict), ("meta", dict), ("snaps", list), ("standard", bool)))
        st = "bad" if not ok else self.seal.check(SEAL, self._payload(raw)) if self.seal is not None else "ok"
        self.changed = "" if st == "ok" else "off" if st == "off" else "bad"
        if self.changed:
            return self._empty()
        return {**self._empty(), **raw, "layer": self._known(raw["layer"])}

    @staticmethod
    def _known(layer: dict) -> dict:
        """Лише те, що ця версія Mozok ще знає: прибрана картка чи показник не має ламати решту."""
        out = {}
        v = layer.get("vitals")
        if isinstance(v, dict):
            v = {k: {a: b for a, b in x.items() if a in names} if names else x for k, x in v.items() for names in [{"power": POWER, "car": {**CAR, "name": 1}, "weather": None}.get(k, ())]
                 if names is None or names and isinstance(x, dict)}
            out["vitals"] = v
        o = layer.get("overview")
        if isinstance(o, dict):
            out["overview"] = {k: [x for x in ids if x in CARDS] for k, ids in o.items() if k in ("order", "hidden") and isinstance(ids, list)}
        c = layer.get("checks")
        if isinstance(c, list):
            out["checks"] = [x for x in c if isinstance(x, dict) and {"id", "title", "entity", "when", "minutes"} <= set(x) and x["when"] in WHEN]
        return {k: x for k, x in out.items() if x}

    @staticmethod
    def _payload(d: dict) -> bytes:
        return json.dumps(d, ensure_ascii=False, sort_keys=True).encode("utf-8")

    def _save(self, d: dict) -> None:
        if self.changed == "off":                # добрий шар лежить на диску, просто не перевірений: не затираємо
            raise AdaptError(NO_VAULT)
        if self._unsure and self.seal.missing(SEAL):      # сховище ожило: файл стерли не через Mozok, і власник має це побачити до першого запису
            self._unsure, self.changed = False, "bad"
            raise AdaptError(CHANGED)
        tmp = self._file.with_suffix(".tmp")
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            if self.changed and self._file.exists():     # чужий вміст — поруч: людина може захотіти подивитись
                self._file.replace(self._file.with_suffix(".bad"))
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
            if self.seal is not None and self.seal.stamp(SEAL, self._payload(d)) is None:
                raise AdaptError(NO_VAULT)       # без печатки наступний старт цього не прийме
            tmp.replace(self._file)
        except OSError:
            if self.seal is not None and not self.changed and self._file.exists():
                try:
                    self.seal.stamp(SEAL, self._payload(self._d))
                except OSError:
                    pass
            raise AdaptError("Зміну не записано на диск. Спробуйте ще раз.") from None
        self._d, self.changed, self._unsure = d, "", False

    # ---- старт ----
    def _count_start(self) -> None:
        try:
            n = int(json.loads(self._boot.read_text(encoding="utf-8"))["starts"])
        except (OSError, ValueError, TypeError, KeyError):
            n = 0
        if n >= BAD_STARTS and self._d["layer"] and not self._d["standard"]:
            try:
                self._save(dict(self._d, standard=True, reason=AUTO))
                self._note("ядро", "adapt.standard", "Адаптацію вимкнено: ядро кілька разів поспіль не втрималось після старту")
            except AdaptError:
                self.forced = self._auto = True
                self._note("ядро", "adapt.standard", "Адаптацію вимкнено: ядро кілька разів поспіль не втрималось після старту")
            n = 0
        self._mark(n + 1)

    def _mark(self, n: int) -> None:
        try:
            self._boot.parent.mkdir(parents=True, exist_ok=True)
            self._boot.write_text(json.dumps({"starts": n}), encoding="utf-8")
        except OSError as e:
            self.log.info("адаптація: лічильник стартів не записано: %r", e)

    def steady(self) -> None:
        """Ядро прожило досить довго або зупиняється за командою: цей старт — вдалий."""
        self._mark(0)

    # ---- хто читає шар ----
    @property
    def active(self) -> bool:
        return not (self._d["standard"] or self.forced)

    def section(self, name: str):
        trial = getattr(self._try, "layer", None)
        if trial is not None:
            return copy.deepcopy(trial.get(name))
        d = self._d                              # словник не міняють, а замінюють цілим: замок не потрібен, і повільний дім не гальмує вікно
        return copy.deepcopy(d["layer"].get(name)) if not (d["standard"] or self.forced) else None

    def vitals(self, base: dict) -> dict:
        return self._merge(base, self.section("vitals") or {})

    @staticmethod
    def _merge(base: dict, over: dict) -> dict:
        out = {k: dict(v) if isinstance(v, dict) else v for k, v in (base or {}).items()}
        for k, v in over.items():
            if isinstance(v, dict):
                out[k] = {**(out.get(k) or {}), **v}
            else:
                out[k] = v
        return out

    # ---- перевірка значення ----
    def _states(self) -> dict[str, dict]:
        try:
            return {s["entity_id"]: s for s in ht._states()}
        except ht.HaToolError as e:
            raise AdaptError(f"{e} Без нього не перевірити, чи є такі сутності.") from None

    def _entity(self, states: dict, eid, what: str, unit: str | None = None) -> str:
        s = states.get(eid) if isinstance(eid, str) and _ENTITY.fullmatch(eid) else None
        if s is None:
            raise AdaptError(f"{what}: сутності «{_clip(eid)}» у Home Assistant немає.")
        got = (s.get("attributes") or {}).get("unit_of_measurement")
        if unit and got != unit:
            raise AdaptError(f"{what}: потрібна сутність в одиницях {unit}, а «{eid}» має {_clip(got) or 'жодних'}.")
        return eid

    def clean(self, name: str, value):
        """Перевірене значення розділу; None — «як у стандарті»."""
        if name not in SECTIONS:
            raise AdaptError("Розділи: " + ", ".join(SECTIONS) + ". Решту Mozok агенти не адаптують.")
        if value is None:
            return None
        return getattr(self, "_clean_" + name)(value)

    def _clean_vitals(self, v) -> dict:
        if not isinstance(v, dict) or not v or set(v) - {"power", "car", "weather"}:
            raise AdaptError("vitals: об'єкт із полями power, car, weather.")
        st, out = self._states(), {}
        for part, names in (("power", POWER), ("car", {**CAR, "name": "авто, назва"})):
            if part not in v:
                continue
            p = v[part]
            if not isinstance(p, dict) or not p or set(p) - set(names):
                raise AdaptError(f"{part}: поля " + ", ".join(names) + ".")
            out[part] = {}
            for k, eid in p.items():
                if k == "name":
                    if not isinstance(eid, str) or not _clip(eid, 40):
                        raise AdaptError("car.name: коротка назва.")
                    out[part][k] = _clip(eid, 40)
                else:
                    unit = "%" if k in ("battery_soc", "level") else None if k == "charging" else "W"
                    out[part][k] = None if eid is None else self._entity(st, eid, names[k], unit)
        if "weather" in v:
            if v["weather"] is not None and not str(v["weather"]).startswith("weather."):
                raise AdaptError("weather: сутність weather.*.")
            out["weather"] = None if v["weather"] is None else self._entity(st, v["weather"], "погода")
        return out

    def _clean_overview(self, v) -> dict:
        if not isinstance(v, dict) or not v or set(v) - {"order", "hidden"}:
            raise AdaptError("overview: об'єкт із полями order і hidden — переліки карток.")
        out = {}
        for k, ids in v.items():
            if not isinstance(ids, list) or any(not isinstance(x, str) or x not in CARDS for x in ids) or len(set(ids)) != len(ids):
                raise AdaptError("Картки: " + ", ".join(CARDS) + ", кожна не більше разу.")
            out[k] = list(ids)
        return out

    def _clean_checks(self, v) -> list[dict]:
        if not isinstance(v, list) or not v or len(v) > MAX_CHECKS:
            raise AdaptError(f"checks: перелік, від 1 до {MAX_CHECKS} перевірок.")
        st, out = self._states(), []
        for c in v:
            if not isinstance(c, dict) or set(c) - {"id", "title", "entity", "when", "value", "minutes"}:
                raise AdaptError("Перевірка: id, title, entity, when, value, minutes.")
            cid, when = c.get("id"), c.get("when")
            if not isinstance(cid, str) or not _ID.fullmatch(cid) or any(x["id"] == cid for x in out):
                raise AdaptError("id перевірки: малі латинські літери, цифри й підкреслення, без повторів.")
            if not isinstance(c.get("title"), str) or not _clip(c["title"]):
                raise AdaptError(f"{cid}: потрібна назва.")
            if when not in WHEN:
                raise AdaptError(f"{cid}: when — " + ", ".join(WHEN) + ".")
            eid, m = self._entity(st, c.get("entity"), cid), c.get("minutes", 0)
            if isinstance(m, bool) or not isinstance(m, int) or not 0 <= m <= 1440:
                raise AdaptError(f"{cid}: minutes — ціле число від 0 до 1440.")
            row = {"id": cid, "title": _clip(c["title"]), "entity": eid, "when": when, "minutes": m}
            if when in ("above", "below"):
                if not _num(c.get("value")):
                    raise AdaptError(f"{cid}: value — число.")
                if self._float(st[eid]) is None and st[eid].get("state") not in ("unavailable", "unknown"):
                    raise AdaptError(f"{cid}: стан «{eid}» — не число.")
                row["value"] = c["value"]
            elif when == "is":
                if not isinstance(c.get("value"), str) or not c["value"] or _clip(c["value"]) != c["value"]:      # обрізане ніколи не збіглося б
                    raise AdaptError(f"{cid}: value — стан, рядок до 60 знаків без лапок «» і пробілів по краях.")
                if c["value"] in ("unavailable", "unknown"):
                    raise AdaptError(f"{cid}: для цього є when: unavailable.")
                row["value"] = c["value"]
            elif "value" in c and c["value"] is not None:
                raise AdaptError(f"{cid}: для «недоступно» value не потрібне.")
            out.append(row)
        return out

    # ---- «було → стане» ----
    @staticmethod
    def _cond(c: dict) -> str:
        value = "" if "value" not in c else f" «{c['value']}»" if c["when"] == "is" else f" {c['value']}"      # слова агента — в лапках: «понад 5 хв» усередині них нічого не означає
        return f"{c['entity']} {WHEN[c['when']]}{value}" + (f" понад {c['minutes']} хв" if c["minutes"] else "")

    def _rule(self, c: dict) -> str:
        return f"«{c['title']}»: {self._cond(c)}"

    def _effective(self, name: str, value) -> dict[str, str]:
        """Розділ людською мовою: рядок → значення (для порівняння)."""
        if name == "vitals":
            v = self._merge(getattr(self.facade.vitals, "base", None) or {}, value or {})
            rows = {POWER[k]: (v.get("power") or {}).get(k) for k in POWER} | {CAR[k]: (v.get("car") or {}).get(k) for k in CAR}
            n = (v.get("car") or {}).get("name")
            return {k: x or "немає" for k, x in {**rows, "авто, назва": f"«{n}»" if n else None, "погода": v.get("weather")}.items()}
        if name == "overview":
            names = {**GROUPS, "jobs": "Завдання", "agents": "Агенти", "data": "Дані", "core": "Ядро"}
            v = value or {}
            show = lambda ids: ", ".join(names.get(i, i) for i in ids)      # noqa: E731
            return {"порядок": show(v.get("order") or []) or "стандартний", "сховано, доки немає проблем": show(v.get("hidden") or []) or "нічого"}
        return {c["id"]: self._rule(c) for c in value or []}

    def diff(self, name: str, old, new) -> str:
        a, b = self._effective(name, old), self._effective(name, new)
        out = []
        for k in [*a, *(k for k in b if k not in a)]:
            if a.get(k) != b.get(k):
                if name == "checks":
                    out += [f"{sign} {rows[k]}" for sign, rows in (("-", a), ("+", b)) if k in rows]
                else:
                    out.append(f"{k}: {a.get(k)} → {b.get(k)}")
        return "\n".join(out)

    # ---- зміни ----
    def _trial(self, layer: dict) -> None:
        """Завантажити кандидата так, як це зробить вікно й вартовий, нічого не змінивши. Бачить його лише цей потік."""
        states = {s["entity_id"]: s for s in ht._states()} if layer.get("checks") else {}
        self._try.layer = layer
        try:
            self.facade.vitals.describe()
            for n in SECTIONS:
                self.diff(n, None, layer.get(n))
            for c in layer.get("checks") or []:
                self._cond(c)
                self._hit(c, states.get(c["entity"]) or {"state": "unavailable"})
        finally:
            self._try.layer = None

    def _apply(self, layer: dict, meta: dict, actor: str, what: str, expect: int | None = None, veto: bool = False) -> None:
        """veto — нове значення: не завантажилось — не записуємо. Повернення до відомого проба не спиняє: несправне треба мати змогу прибрати."""
        try:
            self._trial(layer)
        except Exception as e:                       # noqa: BLE001
            self.log.warning("адаптація: пробне завантаження не вдалося: %r", e)
            if veto:
                raise AdaptError("Пробне завантаження не вдалося, нічого не змінено.") from None
        with self._lock:
            old = self._d
            if expect is not None and (expect != old["rev"] or self.changed):
                raise AdaptError("Відколи запит створено, адаптацію вже змінено. Прочитайте adapt_state і попросіть ще раз.")
            snap = {"id": secrets.token_hex(4), "at": round(self._now()), "by": actor, "what": what, "layer": old["layer"], "meta": old["meta"]}
            self._save(dict(old, rev=old["rev"] + 1, layer=layer, meta=meta, snaps=[*old["snaps"], snap][-KEEP:]))
            was, new = dict_of(old["layer"]), dict_of(layer)
            for k in {*was, *new}:                   # інша умова починає з чистого; інша лише назва — та сама перевірка
                if k not in was or k not in new or self._cond(was[k]) != self._cond(new[k]):
                    self._forget(k)
        self._note(actor, "adapt.change", what)
        self._wake()

    def _wake(self) -> None:
        try:
            self.facade.run_engine_now("watchdog")
        except Exception as e:                       # noqa: BLE001 — зайнятий вартовий прийде за розкладом
            self.log.info("адаптація: вартового не розбуджено: %r", e)

    def _forget(self, cid: str) -> None:
        self._since.pop(cid, None)
        self._bad.pop(cid, None)
        for x in (self._gone, self._miss, self._seen):
            x.discard(cid)
        self._told[cid] = ""

    def put(self, name: str, value, actor: str, why: str = "", expect: int | None = None) -> str:
        value = self.clean(name, value)
        d = self._d
        expect = d["rev"] if expect is None and not self.changed else expect      # від вікна теж: між читанням і записом шар могли змінити
        layer, meta = dict(d["layer"]), dict(d["meta"])
        if value is None:
            layer.pop(name, None)
            meta.pop(name, None)
            what = f"Адаптація: «{SECTIONS[name]}» повернуто до стандарту"
        else:
            layer[name], meta[name] = value, {"by": actor, "at": round(self._now()), "why": why}
            what = f"Адаптація: змінено «{SECTIONS[name]}»"
        self._apply(layer, meta, actor, what, expect, veto=value is not None)
        return what

    def rollback(self, sid: str, actor: str, expect: int | None = None) -> str:
        s = self._snap(sid)
        what = f"Адаптація: повернуто стан до зміни {time.strftime('%d.%m %H:%M', time.localtime(s['at']))}"
        self._apply(copy.deepcopy(s["layer"]), copy.deepcopy(s["meta"]), actor, what, expect)
        return what

    def _snap(self, sid) -> dict:
        s = next((dict(x, layer=self._known(x["layer"])) for x in self._d["snaps"] if x["id"] == sid), None)
        if s is None:
            raise AdaptError("Такого знімка вже немає.")
        return s

    def change(self, body: dict, actor: str) -> dict:
        """Дії людини у вікні."""
        if body.get("reset") == "all":
            self._apply({}, {}, actor, "Адаптація: усе повернуто до стандарту")
        elif body.get("reset") in SECTIONS:
            self.put(body["reset"], None, actor)
        elif isinstance(body.get("rollback"), str):
            self.rollback(body["rollback"], actor)
        elif isinstance(body.get("standard"), bool):
            with self._lock:
                self._save(dict(self._d, standard=body["standard"], reason=""))
                for c in self._d["layer"].get("checks") or []:
                    self._forget(c["id"])
            self._note(actor, "adapt.standard", "Стандартний режим увімкнено: адаптація не діє" if body["standard"] else "Стандартний режим вимкнено: адаптація знову діє")
            self._wake()
        elif body.get("accept") is True and self.changed == "bad":
            with self._lock:
                self._save(dict(self._empty(), rev=secrets.randbelow(10 ** 9) + 1))      # давній запит не збіжиться номером із новим початком
            self._wake()
            self._note(actor, "adapt.change", "Адаптацію, змінену не через Mozok, відкинуто: Mozok стандартний")
        else:
            raise AdaptError("Нічого міняти.")
        return self.describe()

    # ---- показ ----
    def describe(self) -> dict:
        with self._lock:
            d = self._d
            rows = [{"id": n, "title": SECTIONS[n], "diff": [{"title": x.removeprefix("+ ")} for x in self.diff(n, None, d["layer"][n]).split("\n") if x], **(d["meta"].get(n) or {})} for n in SECTIONS if n in d["layer"]]
            return {"standard": not self.active, "forced": self.forced, "note": self._trouble(), "changed": self.changed == "bad", "off": self.changed == "off", "sections": rows,
                    "snaps": [{"id": s["id"], "at": s["at"], "by": s["by"], "title": s["what"]} for s in reversed(d["snaps"])]}

    # ---- власні перевірки ----
    @staticmethod
    def _float(s: dict) -> float | None:
        try:
            x = float(s.get("state"))
            return x if x == x and abs(x) != float("inf") else None
        except (TypeError, ValueError):
            return None

    def _hit(self, c: dict, s: dict) -> bool | None:
        """Чи справджується умова; None — сутність зараз нічого не каже."""
        st = s.get("state")
        if c["when"] == "unavailable":
            return st == "unavailable"
        if st in ("unavailable", "unknown"):
            return None
        if c["when"] == "is":
            return str(st) == c["value"]
        x = self._float(s)
        return None if x is None else x > c["value"] if c["when"] == "above" else x < c["value"]

    def _began(self, c: dict, s: dict, now: float) -> float:
        """Відколи так: для станів це знає сам дім, для чисел — відколи бачимо ми."""
        since = self._since.setdefault(c["id"], now)
        if c["when"] in ("is", "unavailable"):
            try:
                since = datetime.datetime.fromisoformat(str(s["last_changed"])).timestamp()
            except (KeyError, ValueError):
                pass
        return since

    def _look(self, states: dict, known: dict) -> list[tuple[str, str]]:
        """Проблеми за власними перевірками. Без відповіді сутності «відновленням» нічого не вважається: лишається останнє
        відоме — зокрема те, що вартовий пам'ятав до перезапуску ядра (known)."""
        now, out = self._now(), []
        self._retire(known)
        for c in self.section("checks") or []:
            s, cid = states.get(c["entity"]), c["id"]
            was = known.get(PREFIX + cid) if PREFIX + cid not in self._retired else None
            if was and cid not in self._seen and cid not in self._bad and cid not in self._gone:
                if was.endswith(" більше немає"):
                    self._gone.add(cid)
                    self._miss.add(cid)
                else:
                    self._bad[cid] = was.partition("»: ")[2] or was
            if s is None and cid in self._miss:
                self._gone.add(cid)
                self._seen.add(cid)
            elif s is None:
                self._miss.add(cid)
            else:
                self._miss.discard(cid)
                self._gone.discard(cid)
                hit = self._hit(c, s)
                (self._seen.discard if hit is None else self._seen.add)(cid)
                if hit:
                    if now - self._began(c, s, now) >= c["minutes"] * 60:
                        self._bad[cid] = "немає відповіді" if c["when"] == "unavailable" else _clip(s["state"], 40)
                elif hit is False:
                    self._since.pop(cid, None)
                    self._bad.pop(cid, None)
            if cid in self._gone:
                out.append((PREFIX + cid, f"Власна перевірка «{c['title']}»: сутності {c['entity']} більше немає"))
            elif cid in self._bad:
                out.append((PREFIX + cid, f"Власна перевірка «{c['title']}»: {self._bad[cid]}"))
            if cid in self._gone or cid in self._bad:
                self._told[cid] = self._cond(c)
        return out

    def _retire(self, known: dict) -> None:
        """Чиї проблеми більше не наші: перевірку прибрано, вимкнено чи змінено. Рахує той самий обхід, що й дивиться на умови:
        зміна посеред обходу дістанеться або цьому, або наступному, але не загубиться між ними."""
        now = {PREFIX + c["id"]: self._cond(c) for c in self.section("checks") or []}
        self._retired = {k for k in known if k.startswith(PREFIX) and k != LAYER and (k not in now or self._told.get(k.removeprefix(PREFIX), now[k]) != now[k])}

    def run(self, _wd=None, mem=None, _auth=True) -> list[tuple[str, str]]:
        if self.changed == "off" or self._unsure:      # сховище паролів могло прокинутись
            with self._lock:
                self._d = self._load()
        known = (mem or {}).get("known") or {}
        with self._lock:
            self._retired = set()
            if self._trouble() or not self.section("checks"):
                self._retire(known)
                return [(LAYER, self._trouble())] if self._trouble() else []      # шар вимкнула не людина: мовчати про це не можна
        ops = getattr(self.facade, "ops", None)
        if ops is not None and ops.settling():
            raise RuntimeError("Home Assistant перезапускається")      # вартовий лишить те, що знав
        states = {s["entity_id"]: s for s in ht._states()}
        with self._lock:
            return self._look(states, known)

    def retired(self, key: str) -> bool:
        """Чи тихо зняти відому проблему — за останнім обходом."""
        return key in self._retired

    def rows(self) -> list[dict]:
        """Живі рядки картки: кожна перевірка своїм рядком."""
        if self._trouble():
            return [{"id": LAYER, "state": "warn", "title": self._trouble(), "detail": ""}]
        with self._lock:
            return [{"id": PREFIX + c["id"], "state": "warn" if c["id"] in self._bad or c["id"] in self._gone else "ok" if c["id"] in self._seen else "unknown",
                     "title": f"{c['title']}: {self._bad[c['id']]}" if c["id"] in self._bad else c["title"], "detail": "сутності більше немає" if c["id"] in self._gone else self._cond(c)}
                    for c in self.section("checks") or []]


def dict_of(layer: dict) -> dict:
    return {c["id"]: c for c in layer.get("checks") or []}


def register(reg, a: Adapt) -> None:
    reg.register(Check("own", "Власні перевірки", GROUP, (PREFIX,), "Власні перевірки: усе гаразд", a.run,
                       "Умови, додані саме для цього дому, поверх стандартних перевірок. Перевіряються з кожним обходом вартового, типово раз на 15 хвилин.", rows=a.rows, retired=a.retired))


# ---- інструменти агентів ----
MCP_TOOLS: dict[str, dict] = {
    "adapt_state": {"read": True, "description": "Адаптація Mozok під цей дім: що змінено проти стандарту, ким, знімки для повернення, і що взагалі можна змінити (sections).", "params": {}},
    "adapt_set": {"description": "Адаптувати розділ Mozok (запит власнику з «було → стане»). section: vitals — сутності за показниками «Огляду»: {power: {load, grid, solar, battery_power (W), battery_soc (%)}, "
                                 "car: {name, level (%), charging}, weather}, null у полі — прибрати показник; overview — {order: [картки], hidden: [картки]}; checks — ПОВНИЙ перелік власних перевірок "
                                 "[{id, title, entity, when: above|below|is|unavailable, value, minutes}], обхід — раз на 15 хв, коротші сплески не видно. value=null — повернути розділ до стандарту. why — навіщо, одним реченням.",
                  "params": {"section": "string", "value": "any", "why": "string"}},
    "adapt_rollback": {"description": "Повернути адаптацію до знімка (id з adapt_state). Запит власнику.", "params": {"snapshot": "string"}},
}


def mcp_read(facade, _tool: str, _args: dict) -> dict:
    a: Adapt = facade.adapt
    with a._lock:
        return {**a.describe(), "layer": copy.deepcopy(a._d["layer"]), "sections_available": SECTIONS, "cards": list(CARDS), "now": {n: a._effective(n, a.section(n)) for n in SECTIONS}}


def mcp_plan(facade, tool: str, args: dict) -> tuple[dict, str, str, str, str]:
    a: Adapt = facade.adapt
    if a.changed == "off":
        raise AdaptError(NO_VAULT)
    if a.changed:
        raise AdaptError(CHANGED + " Спершу власник має переглянути це в налаштуваннях.")
    with a._lock:
        rev, layer = a._d["rev"], a._d["layer"]
    if tool == "adapt_rollback":
        s = a._snap(args.get("snapshot"))
        diff = "\n".join(f"[{SECTIONS[n]}]\n{x}" for n in SECTIONS if (x := a.diff(n, layer.get(n), s["layer"].get(n))))
        if not diff:
            raise AdaptError("Знімок не відрізняється від того, що є зараз.")
        return {"snapshot": s["id"], "rev": rev}, "confirm", "Повернути адаптацію Mozok", time.strftime("%d.%m %H:%M", time.localtime(s["at"])), WAS + diff
    name, why = args.get("section"), _clip(args.get("why"), 300)
    if "value" not in args:
        raise AdaptError("value: значення розділу або null.")
    if not why:
        raise AdaptError("why: навіщо ця зміна, одним реченням.")
    value = args["value"]
    if isinstance(value, str):                       # деякі клієнти MCP шлють об'єкт текстом
        try:
            value = json.loads(value)
        except ValueError:
            pass
    value = a.clean(name, value)
    diff = a.diff(name, layer.get(name), value)
    if not diff:
        raise AdaptError("Нічого не зміниться.")
    return ({"section": name, "value": value, "why": why, "rev": rev}, "confirm", "Адаптувати Mozok", SECTIONS[name],
            WAS + diff + (f"\n{RHYTHM}" if name == "checks" and value else "") + f"\n\nНавіщо (слова агента): {why}" + ("\nЗараз увімкнено стандартний режим: зміна подіє, коли його вимкнуть." if not a.active else ""))


def mcp_execute(facade, tool: str, args: dict, actor: str) -> str:
    if tool == "adapt_rollback":
        return facade.adapt.rollback(args["snapshot"], actor, args["rev"])
    return facade.adapt.put(args["section"], args["value"], actor, args["why"], args["rev"])

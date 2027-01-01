"""Що небезпечно вмикати (AH-256): список сутностей, захищених від агентів, і підказки, що до нього додати.

Замки, ворота (cover), клапани, сигналізація й сирени закриті для агентів за доменом (ha_tools.FORBIDDEN). Але реле
воріт — звичайний switch, насос — теж, кнопка «їзда без ключа» в машини — button. Їх ядро відрізнити не може, тому
питає власника: показує кандидатів за назвами й дає відмітити. Відмічене агент не чіпає ні викликом служби, ні через
автоматизацію чи скрипт, і сам відмічений скрипт чи автоматизацію не переписує (перевірка — у ha_tools).

Межі й чесні застереження:
  * список змінює лише людина у вікні Mozok; інструмента для агентів немає;
  * список лежить у теці стану (`state/ha_protected.json`). Вартовий файлів не пускає туди агентів, запущених із
    Mozok, але це запобіжник, а не межа: програма під тим самим користувачем Windows файл змінити може. Тому
    пошкоджений файл не означає «нічого не захищено» (див. нижче), а кожна зміна через вікно йде в журнал;
  * записи `ha.protected` з config.yaml діють лише після того, як їх перенесено сюди (це робиться на старті, з рядком
    у журналі): стерти їх у config.yaml — не означає зняти захист; зняти можна тільки у вікні;
  * кандидати — лише підказка за назвою: Mozok нічого не захищає сам і нічого не знімає сам;
  * файл запечатано (seal.py, AH-269): відбиток вмісту рахується із секретом зі сховища паролів Windows. Список,
    змінений чи стертий не через Mozok, не діє мовчки: записи з нього лишаються закритими, а разом із ними — усі
    домени, де служба щось фізично робить, доки власник у вікні не перегляне список і не прийме його;
  * якщо файл списку не читається цілком, агентам закрито всі домени, де служба щось фізично робить (вимикачі,
    кнопки, скрипти, автоматизації…): серед відміченого власником були й сутності з нічого не кажучими назвами,
    і вгадати їх нема з чого. Ядро раз на пів хвилини пробує прочитати файл знову (його міг тримати антивірус чи
    бекап); якщо він справді зіпсований — власник у вікні явно починає список заново, а файл лишається копією.
    Один негодящий запис решту списку не скасовує.
"""
from __future__ import annotations
import fnmatch
import hashlib
import json
import pathlib
import re
import threading
import time

from . import paths
from . import seal as sl
from .file_seal import REDO, FileSeal
from .snapshot import _line

FILE = paths.STATE / "ha_protected.json"
SEAL = "ha_protected"
REMIND_EVERY = 6 * 3600        # як часто вартовий перечитує стани HA заради нагадування
REMIND_AFTER = 24 * 3600       # новий кандидат має провисіти добу: пристрої під час сполучення міняють назви
REMIND_RECHECK = 600           # «запису нічого не відповідає» кажемо лише після другого читання за десять хвилин:
                               # одразу після старту HA половини сутностей ще немає
DISK_EVERY = 60                # як часто звіряти файл на диску з тим, що в пам'яті
MAX_PATTERNS = 500
PER_GROUP = 80                 # кандидатів однієї групи у вікні; решта — числом
_ENTITY = re.compile(r"[a-z_][a-z0-9_]*\.[a-z0-9_]+")
_PATTERN = re.compile(r"[a-z0-9_*?]+\.[a-z0-9_*?]+")

# Домени, де звичайна служба (turn_on, press, set_value) може зробити щось фізичне. Замки, ворота й решта з
# ha_tools.FORBIDDEN сюди не входять: вони закриті завжди.
DOMAINS = frozenset(("switch", "button", "input_button", "input_boolean", "number", "input_number", "select", "input_select",
                     "script", "automation", "water_heater", "climate", "fan", "humidifier", "remote", "vacuum", "text", "input_text"))
# (id групи, назва, слова в id чи назві сутності). Слова — початки: «ворот» знайде й «ворота», і «воротами».
# Слова з пробілом чи підкресленням — сполука з початків сусідніх слів («тепл підлог» знайде й «теплої підлоги»).
GROUPS = (
    ("gate", "Ворота, хвіртки, двері", ("gate", "garage", "wicket", "barrier", "door", "opener", "strike", "intercom", "shutter", "ворот",
                                        "воріт", "хвіртк", "гараж", "шлагбаум", "брам", "двер", "домофон", "ролет")),
    ("lock", "Замки й охорона", ("lock", "unlock", "alarm", "siren", "security", "disarm", "arm_away", "nfc", "замок", "замк", "охорон",
                                 "сигналіз", "сирен", "тривог")),
    ("car", "Автомобіль", ("homelink", "keyless", "valet", "sentry", "speed_limit", "frunk", "trunk", "charge_port", "remote_start", "honk",
                           "charging", "charger", "eveus", "багажник", "зарядк", "зарядн")),
    ("water", "Вода: насоси, клапани, полив", ("pump", "valve", "irrigation", "sprinkler", "watering", "water_main", "well", "насос", "клапан",
                                               "полив", "кран", "свердловин")),
    ("heat", "Нагрів і газ", ("boiler", "heater", "heating", "furnace", "stove", "oven", "kettle", "sauna", "fireplace", "iron", "gas", "бойлер",
                             "котел", "котл", "обігрів", "плит", "духов", "газ", "газов", "чайник", "тепл підлог", "водонагрів",
                             "саун", "камін", "праск")),
    ("power", "Живлення будинку", ("inverter", "generator", "breaker", "contactor", "mains", "grid", "ups", "discharge", "інвертор",
                                  "генератор", "контактор", "автомат ввод", "ввід", "розряд")),
    ("keep", "Те, що не можна вимикати", ("fridge", "freezer", "refrigerator", "aquarium", "холодильник", "морозил", "акваріум")),
)
# Короткі слова — лише окремим словом (дозволено одну літеру закінчення: lock → locks, газ → газу):
# «ups» не має ловити «upset», «газ» — «газон», «плит» — «плитка», «well» — «wellness».
_WHOLE = frozenset(("ups", "gas", "газ", "nfc", "кран", "lock", "oven", "gate", "pump", "плит", "door", "well", "iron", "grid", "honk", "ввід"))
# Слово поруч, яке скасовує певні ключі (не всю назву): замок від дітей на розетці, мелодія сигналу, градус
# відкриття термоголовки, зарядка телефона. «Обігрівач у дитячій» лишається обігрівачем.
_ALARM = ("alarm", "siren", "сигналіз", "сирен", "тривог")
_CHARGE = ("charger", "charging", "зарядк", "зарядн")
_NOT = {"child": ("lock",), "ringtone": _ALARM, "volume": _ALARM, "melody": _ALARM, "мелодія": _ALARM, "sensitivity": _ALARM,
        "brightness": _ALARM + ("door", "gate", "garage"), "degree": ("valve", "клапан"), "bell": ("door", "двер"),
        "phone": _CHARGE, "usb": _CHARGE, "laptop": _CHARGE, "телефон": _CHARGE, "телефона": _CHARGE, "телефону": _CHARGE, "телефонів": _CHARGE,
        "ноутбук": _CHARGE, "ноутбука": _CHARGE}
_SPLIT = re.compile(r"[^0-9a-zа-яіїєґ']+")


class ProtectError(ValueError):
    """Помилка з текстом для людини."""


def _words(text: str) -> list[str]:
    return [w for w in _SPLIT.split(str(text or "").lower().replace("ʼ", "'").replace("’", "'")) if w]


def _has(key: str, words: list[str]) -> bool:
    parts = re.split(r"[ _]", key)
    if len(parts) > 1:
        return any(all(words[i + j].startswith(p) for j, p in enumerate(parts)) for i in range(len(words) - len(parts) + 1))
    if key in _WHOLE:
        return any(w == key or (w.startswith(key) and len(w) == len(key) + 1) for w in words)
    return any(w.startswith(key) for w in words)


def group_of(entity_id: str, name: str = "") -> str | None:
    """Група, під яку сутність підпадає за назвою, або None. Домен має бути з тих, де служба щось фізично робить."""
    domain, _, obj = str(entity_id).lower().partition(".")
    if domain not in DOMAINS:
        return None
    if domain == "water_heater":
        return "heat"
    for part in (obj, name):                    # id і назва — окремо: слова з різних частин у сполуку не зливаються
        words = _words(part)
        if not words:
            continue
        cancel = {k for w in words for k in _NOT.get(w, ())}
        for gid, _title, keys in GROUPS:
            if any(k not in cancel and _has(k, words) for k in keys):
                return gid
    return None


def covered(entity_id: str, patterns) -> bool:
    eid = str(entity_id).lower()
    return any(fnmatch.fnmatchcase(eid, p) for p in patterns)


def candidates(states: list[dict], patterns=(), per_group: int | None = PER_GROUP) -> tuple[list[dict], int]:
    """(сутності, які варто показати власникові, скільки ще не вмістилось). За групами, у групі за назвою."""
    order = {g[0]: i for i, g in enumerate(GROUPS)}
    exact = set(patterns)
    rows = []
    for s in states or []:
        eid = s.get("entity_id") if isinstance(s, dict) else None
        if not isinstance(eid, str) or not _ENTITY.fullmatch(eid):
            continue
        name = (s.get("attributes") or {}).get("friendly_name") if isinstance(s.get("attributes"), dict) else ""
        name = name if isinstance(name, str) else ""
        gid = group_of(eid, name)
        if gid:
            prot = covered(eid, patterns)             # by_pattern: закрито шаблоном, а не власним записом — зняти окремо не можна
            rows.append({"id": eid, "name": _line(name or eid, 120), "group": gid, "protected": prot, "by_pattern": prot and eid not in exact})
    rows.sort(key=lambda r: (order[r["group"]], r["name"].lower(), r["id"]))
    if per_group is None:
        return rows, 0
    out, used = [], {}
    for r in rows:                                    # обрізаємо в кожній групі окремо: велика група не ховає решту
        used[r["group"]] = used.get(r["group"], 0) + 1
        if used[r["group"]] <= per_group or r["protected"]:
            out.append(r)
    return out, len(rows) - len(out)


def clean_pattern(p) -> str:
    """Запис списку: id сутності або шаблон із * та ?. Домен — назва або сама «*»; у шаблоні назви має лишатись
    щонайменше три звичайні знаки, інакше він закрив би агентам пів дому («*.*», «switch.*», «*.a*»)."""
    if not isinstance(p, str):
        raise ProtectError("Запис списку має бути текстом: id сутності або шаблон на зразок switch.gate_*.")
    p = p.strip().lower()
    if len(p) > 200 or not _PATTERN.fullmatch(p):
        raise ProtectError(f"«{_line(p, 60)}» не схоже на id сутності. Приклад: switch.gate_relay або automation.gates_*.")
    domain, obj = p.split(".", 1)
    wild = "*" in p or "?" in p
    if domain != "*" and ("*" in domain or "?" in domain):
        raise ProtectError("У шаблоні домен пишеться повністю (switch, button, automation…) або однією зірочкою.")
    if wild and len(re.sub(r"[*?_]", "", obj)) < 3:
        raise ProtectError("Шаблон надто широкий: у назві після крапки має бути щонайменше три літери чи цифри.")
    if not wild and not _ENTITY.fullmatch(p):
        raise ProtectError(f"«{_line(p, 60)}» не схоже на id сутності. Приклад: switch.gate_relay або automation.gates_*.")
    return p


class Protect:
    """Список захищеного: читання для ha_tools, перегляд і зміна для вікна."""

    def __init__(self, facade, log, path: pathlib.Path = FILE, states=None, now=time.time, seal=None):
        self.facade, self.log, self.path, self._now = facade, log, path, now
        self.seal = seal                           # seal.Seal або None (тести без печатки)
        self._fs = FileSeal(seal, SEAL)
        self._loose = False                        # файл записано без печатки вже за цей запуск
        self.unsealed = False                      # печатка є, але файл зараз без неї (сховище паролів недоступне)
        self.unsigned = False                      # файл читається, але змінений не через Mozok
        self.vanished = False                      # запечатаний файл зник
        self._remind: tuple[float, list] | None = None
        self._remind_gap = REMIND_EVERY
        self._stale_seen: set[str] = set()         # що не мало відповідників під час попереднього читання станів
        self._disk_at = 0.0
        self._states = states                      # функція, що дає стани HA; у тестах підмінюється
        self._lock = threading.RLock()
        self.broken = False                        # файл є, але не читається цілком
        self.lost = 0                              # записів у файлі, які не вдалося прочитати (решта діє)
        self._over: set[str] = set()               # записи config.yaml, що не вмістились у файл: діють до перезапуску
        self._tried = 0.0
        self._data = {"patterns": [], "legacy": [], "seen": [], "reviewed": None, "first": {}, "stale_ok": []}
        self._load()
        self.sync_config()

    def _load(self) -> None:
        """Прочитати файл. Немає файла — порожній список; не читається чи не розбирається — broken."""
        self._tried = self._now()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or not isinstance(raw.get("patterns"), list):
                raise ValueError("немає переліку patterns")
        except FileNotFoundError:
            if self.broken:                                  # зіпсований файл хтось прибрав: це не «новий дім», список усе ще втрачено
                return
            if self.seal is not None and self.seal.missing(SEAL):     # запечатаний файл стерли: це теж не «новий дім»
                if not self.vanished:
                    self.log.error("захист від агентів: файл списку зник — агентам закрито всі домени, де служба щось робить")
                    self._say("protect.broken", False, "Файл списку захищеного від агентів зник: агентам закрито всі вимикачі, кнопки, "
                              "скрипти й автоматизації, доки власник не почне список заново")
                self.broken = self.vanished = True
                return
            raw = {"patterns": []}
        except (OSError, ValueError) as e:                   # зайнятий іншою програмою або зіпсований
            if not self.broken:
                self.broken = True
                self.log.error("захист від агентів: файл списку не читається (%r) — агентам закрито всі домени, де служба щось робить", e)
                self._say("protect.broken", False, "Список захищеного від агентів не читається: агентам закрито всі вимикачі, "
                          "кнопки, скрипти й автоматизації, доки файл не прочитається або власник не почне список заново")
            return
        pats, lost = set(), 0
        for p in raw["patterns"]:
            try:
                pats.add(clean_pattern(p))
            except ProtectError:
                lost += 1                                    # один негодящий запис решту не скасовує
        legacy = [x.lower() for x in raw.get("legacy") or [] if isinstance(x, str) and 0 < len(x) <= 200] if isinstance(raw.get("legacy"), list) else []
        seen = [x for x in raw.get("seen") or [] if isinstance(x, str) and _ENTITY.fullmatch(x)][:5000] if isinstance(raw.get("seen"), list) else []
        rev = raw.get("reviewed")
        num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)      # noqa: E731
        # Позначки нагадувань (поза печаткою, на захист не впливають): коли кандидата вперше побачено й які записи
        # вже під час перегляду не мали відповідників (про них власник знає — не нагадуємо).
        first = {k: float(v) for k, v in raw.get("first", {}).items() if isinstance(k, str) and _ENTITY.fullmatch(k) and num(v)} if isinstance(raw.get("first"), dict) else {}
        quiet = [x for x in raw.get("stale_ok") or [] if isinstance(x, str) and len(x) <= 200][:MAX_PATTERNS] if isinstance(raw.get("stale_ok"), list) else []
        self._data = {"patterns": sorted(pats), "legacy": sorted(set(legacy)), "seen": seen,
                      "reviewed": rev if num(rev) else None, "first": dict(sorted(first.items())[:2000]), "stale_ok": quiet}
        self.broken, self.vanished, self.lost = False, False, lost
        if lost:
            self.log.error("захист від агентів: %d записів списку не прочитано, решта діє", lost)
        self._check_seal(raw)

    def _say(self, action: str, ok: bool, text: str) -> None:
        journal = getattr(self.facade, "journal", None)
        if journal is not None:
            try:
                journal.add("ядро", action, ok, text)
            except Exception:                                # noqa: BLE001 — журнал не має зупиняти читання списку
                self.log.exception("захист від агентів: рядок журналу не записано")

    @staticmethod
    def _payload(data: dict) -> bytes:
        """Те, що покриває печатка: самі записи. Позначки перегляду на захист не впливають."""
        return json.dumps({"patterns": data.get("patterns"), "legacy": data.get("legacy") or []}, ensure_ascii=False, sort_keys=True).encode("utf-8")

    def _check_seal(self, raw: dict) -> None:
        if self.seal is None:
            return
        self._judge(self._fs.state(self._payload(raw), raw.get("seal")))

    def _verify(self, force: bool = False) -> None:
        """Сховище мовчало під час читання (AH-332): щойно воно відповість, звірити прочитане. Список, з якого щось викреслили,
        відчинив би агентам викреслене."""
        st = self._fs.again(force)
        if st is None:
            return
        if st != REDO:
            self._judge(st)
        if st == REDO or st == sl.OK and self._loose:        # поки сховище мовчало, список змінювали: на диску він без печатки
            try:
                self._write(self._data)
            except OSError as e:
                self.unsealed = True
                self._fs.owe()
                self.log.error("захист від агентів: список не запечатано (%r)", e)

    def _judge(self, st: str) -> None:
        was = self.unsigned
        self.unsigned = st == sl.BAD or st == sl.OFF and was      # сховище змовкло: уже помічене не стає довіреним
        self.unsealed = st == sl.OFF or (st == sl.NEW and self.path.exists())      # нового дому без файла це не стосується
        if st == sl.NEW and self.path.exists() and not self.lost:      # файл із версії без печатки: приймаємо й запечатуємо
            try:                                             # (із нечитаними записами — ні: запис стер би їх; це зробить власник)
                self._write(self._data)
                if not self.unsealed:
                    self._say("protect.seal", True, "Список захищеного від агентів запечатано: зміни не через Mozok тепер буде видно")
            except OSError as e:
                self._fs.owe()
                self.log.error("захист від агентів: список не запечатано (%r)", e)
        elif self.unsigned and not was:
            self.log.error("захист від агентів: файл списку змінено не через Mozok — агентам закрито всі домени, де служба щось робить")
            self._say("protect.unsigned", False, "Список захищеного від агентів змінено не через Mozok: записи з нього діють, і разом із ними "
                      "агентам закрито всі вимикачі, кнопки, скрипти й автоматизації, доки власник не перегляне список у вікні")
        elif was and not self.unsigned:
            self._say("protect.unsigned", True, "Список захищеного від агентів знову з печаткою Mozok")

    def _heal(self, force: bool = False) -> None:
        """Поки файл не читається — пробувати знову: його міг тримати антивірус чи бекап, або його відновили з копії."""
        with self._lock:
            self._verify(force)
            if not (self.broken or self.unsigned) or (not force and 0 <= self._now() - self._tried < 30):
                return
            was = self.broken
            self._load()
            if self.broken or self.unsigned:
                return
            if was:
                self.log.info("захист від агентів: файл списку знову читається")
                self._say("protect.broken", True, "Список захищеного від агентів знову читається")
        self.sync_config()

    # ---- config.yaml: лише джерело для перенесення ----
    def _from_config(self) -> tuple[list[str], list[str]]:
        """(придатні записи, давні записи довільного вигляду) з `ha.protected`."""
        good, odd = [], []
        try:
            raw = self.facade.config.get("ha.protected", [])
        except Exception:                                    # noqa: BLE001
            raw = []
        for p in raw if isinstance(raw, list) else []:
            if not isinstance(p, str) or not p.strip() or len(p) > 200:
                continue
            try:
                good.append(clean_pattern(p))
            except ProtectError:
                odd.append(p.strip().lower())                # діє, як діяв: порівнюється як шаблон з id сутності
        return good, odd

    def sync_config(self) -> list[str]:
        """Перенести нові записи з config.yaml у файл стану. Лише додає; повертає перенесене."""
        if self.broken or self.unsigned:                     # запис запечатав би список, якого власник ще не бачив
            return []
        good, odd = self._from_config()
        with self._lock:
            new_p = sorted(set(good) - set(self._data["patterns"]))
            new_l = sorted(set(odd) - set(self._data["legacy"]))
            room = MAX_PATTERNS - len(self._data["patterns"]) - len(self._data["legacy"])
            if not (new_p or new_l):
                return []
            if len(new_p) + len(new_l) > room:
                self.log.error("захист від агентів: у config.yaml більше записів, ніж вміщає список (%d); зайві лишаються тільки там і діють, доки вони там є", MAX_PATTERNS)
                fit_p = new_p[:max(room, 0)]
                fit_l = new_l[:max(room - len(fit_p), 0)]
                self._over = {*new_p[len(fit_p):], *new_l[len(fit_l):]}
                new_p, new_l = fit_p, fit_l
            data = dict(self._data, patterns=sorted({*self._data["patterns"], *new_p}), legacy=sorted({*self._data["legacy"], *new_l}))
            if self.lost:                                    # запис стер би нечитані рядки файла: нове діє до перезапуску, а збереже власник
                self._over |= {*new_p, *new_l}
                return []
            try:
                self._write(data)
            except OSError as e:
                self.log.error("захист від агентів: записи з config.yaml не перенесено на диск (%r); до перезапуску вони діють", e)
            self._data = data
        added = new_p + new_l
        if added:
            self._say("protect.import", True, "Закрито від агентів (з config.yaml): " + ", ".join(added[:20])
                      + (f" і ще {len(added) - 20}" if len(added) > 20 else ""))
        return added

    # ---- читання ----
    def _fetch(self) -> list[dict]:
        if self._states is not None:
            return self._states()
        from . import ha_tools
        return ha_tools._states()

    def patterns(self) -> list[str]:
        """Усе, що закрито агентам. Читається щоразу наново тими, хто перевіряє дії агентів.
        Файл списку не читається — закрито всі домени, де служба щось фізично робить: відмічене власником могло мати
        будь-яку назву, тож вгадувати нема з чого. Краще зайва відмова агентові, ніж відчинені ворота."""
        self._heal()
        self._watch_disk()
        with self._lock:
            out = {*self._data["patterns"], *self._data["legacy"], *self._over}
            broken = self.broken or self.unsigned
        if broken:
            good, odd = self._from_config()
            out |= {*good, *odd, *(d + ".*" for d in DOMAINS)}
        return sorted(out)

    def _own(self) -> list[str]:
        """Записи списку для вікна. Поки файл не читається — те, що відомо з config.yaml (воно ввійде в новий список)."""
        with self._lock:
            out = {*self._data["patterns"], *self._data["legacy"]}
            broken = self.broken or self.unsigned
        if broken:
            good, odd = self._from_config()
            out |= {*good, *odd}
        return sorted(out)

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        mac = self._fs.stamp(self._payload(data))
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(dict(data, seal=mac) if mac else data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            if mac:                                          # сховище вже знає новий відбиток, а файл лишився старим:
                try:                                         # повертаємо відбиток того, що на диску, інакше старт побачив би «змінено»
                    self.seal.stamp(SEAL, self._payload(self._data))
                except OSError:
                    pass
            raise
        self.unsealed = self._loose = self.seal is not None and not mac
        self._disk_at = self._now()

    def _digest(self) -> str:
        """Відбиток того, що зараз діє: власник приймає саме той список, який бачив у вікні."""
        with self._lock:
            return hashlib.sha256(self._payload(self._data)).hexdigest()[:24]

    def _watch_disk(self) -> None:
        """Файл підмінили чи стерли, поки ядро працює: у пам'яті — справжній список, тож повертаємо його на диск.
        Лише коли пам'ять сама в порядку (список не зламаний і не чекає на перегляд)."""
        if self.seal is None or self.unsealed:
            return
        with self._lock:
            now = self._now()
            if self.broken or self.unsigned or 0 <= now - self._disk_at < DISK_EVERY:
                return
            self._disk_at = now
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                same = isinstance(raw, dict) and self.seal.state(SEAL, self._payload(raw), raw.get("seal")) in (sl.OK, sl.OFF)
            except FileNotFoundError:
                if not (self._data["patterns"] or self._data["legacy"] or self.seal.missing(SEAL)):
                    return                                   # списку ще не було
                same = False
            except (OSError, ValueError):
                return                                       # файл саме пишуть або тримає антивірус: звіримо наступного разу
            if same:
                return
            try:
                self._write(self._data)
            except OSError as e:
                self.log.error("захист від агентів: файл списку змінено не через Mozok, а повернути його не вдалося (%r)", e)
                return
        self.log.error("захист від агентів: файл списку змінено чи стерто не через Mozok під час роботи — повернуто список із пам'яті")
        self._say("protect.restored", False, "Файл списку захищеного від агентів змінено чи стерто не через Mozok, поки ядро працювало: "
                  "список повернуто з пам'яті, нічого не відкрилось")

    def describe(self) -> dict:
        """Для вікна: кандидати за групами, решта записів списку, скільки нового з останнього перегляду."""
        self._heal()
        pats = self._own()
        try:
            states, error = self._fetch(), None
            if not isinstance(states, list):
                raise TypeError("стани не списком")
        except Exception as e:                               # noqa: BLE001 — без HA список усе одно видно й можна правити
            self.log.info("захист від агентів: стани Home Assistant не прочитано: %r", e)
            states, error = [], "Home Assistant не відповідає: кандидатів зараз не видно, але список можна правити."
        cands, hidden = candidates(states, pats)
        ids = [s["entity_id"] for s in states if isinstance(s, dict) and isinstance(s.get("entity_id"), str)]
        names = {s["entity_id"]: (s.get("attributes") or {}).get("friendly_name") for s in states
                 if isinstance(s, dict) and isinstance(s.get("entity_id"), str) and isinstance(s.get("attributes"), dict)}
        shown = {c["id"] for c in cands}
        extra = [{"pattern": p, "name": _line(names.get(p) if isinstance(names.get(p), str) else "", 120), "exact": bool(_ENTITY.fullmatch(p)),
                  "matches": sum(1 for i in ids if fnmatch.fnmatchcase(i, p)) if error is None else None}
                 for p in pats if p not in shown]
        with self._lock:
            seen, reviewed = set(self._data["seen"]), self._data["reviewed"]
        fresh = {c["id"] for c in cands if not c["protected"] and c["id"] not in seen}
        return {"groups": [{"id": g, "title": t} for g, t, _k in GROUPS], "candidates": [dict(c, new=c["id"] in fresh) for c in cands],
                "extra": extra, "reviewed": reviewed, "new": len(fresh), "protected": len(pats), "error": error, "broken": self.broken,
                "lost": self.lost, "hidden": hidden, "stale": sum(1 for x in extra if x["matches"] == 0),
                "unsigned": self.unsigned, "vanished": self.vanished,
                "sealed": self.seal is not None and not self.unsigned and not self.broken and not self.unsealed,
                "over": sorted(self._over), "digest": self._digest()}

    def known_problems(self) -> list[tuple[str, str]]:
        """Те саме, що problems(), але лише вже відоме: без звернення до Home Assistant (для бейджа розділу, AH-273)."""
        self._watch_disk()                                   # огляд будується щокілька секунд: звідси й «раз на хвилину»
        out = []
        if self.broken or self.unsigned:
            out.append(("protect:list", ""))
        cached = self._remind
        return out + list(cached[1] if cached else [])

    def problems(self) -> list[tuple[str, str]]:
        """Для вартового: список зламано чи змінено не через Mozok; є нові кандидати; записам уже нічого не відповідає.

        Стани HA заради цього читаються раз на кілька годин. Новий кандидат має провисіти добу (час першої появи
        лежить у файлі, тож перезапуск ядра відлік не скидає). «Запису нічого не відповідає» кажемо лише про те, що
        мало відповідники під час останнього перегляду, і лише після другого читання: одразу після старту Home
        Assistant частини сутностей ще немає."""
        self._heal()
        self._watch_disk()
        out = []
        if self.broken:
            out.append(("protect:list", "Файл списку захищеного від агентів зник" if self.vanished else "Список захищеного від агентів не читається"))
        elif self.unsigned:
            out.append(("protect:list", "Список захищеного від агентів змінено не через Mozok: перегляньте його в налаштуваннях"))
        now, cached = self._now(), self._remind
        if cached is not None and 0 <= now - cached[0] < self._remind_gap:
            return out + list(cached[1])
        rows = list(cached[1]) if cached else []
        try:
            states = self._fetch()
            if isinstance(states, list) and states:          # порожня відповідь — HA ще піднімається: нічого не знаємо
                pats = self._own()
                cands, _hidden = candidates(states, pats)
                ids = [s["entity_id"] for s in states if isinstance(s, dict) and isinstance(s.get("entity_id"), str)]
                with self._lock:
                    seen, reviewed, quiet = set(self._data["seen"]), self._data["reviewed"], set(self._data["stale_ok"])
                    first = dict(self._data["first"])
                fresh = [c["id"] for c in cands if not c["protected"] and c["id"] not in seen]
                born = {i: first.get(i, now) for i in fresh}
                if born != first:                            # нові кандидати отримали час появи; зниклі — забуто
                    self._note(first=born)
                due = sum(1 for i in fresh if now - born[i] >= REMIND_AFTER)
                stale = {p for p in pats if p not in quiet and not any(fnmatch.fnmatchcase(i, p) for i in ids)}
                sure = stale & self._stale_seen              # двічі поспіль
                self._remind_gap = REMIND_RECHECK if stale - self._stale_seen else REMIND_EVERY
                self._stale_seen = stale
                rows = []
                if reviewed and due:
                    rows.append(("protect:new", f"З'явились пристрої, які, можливо, небезпечно вмикати агентам: {due}. Перегляньте список у налаштуваннях"))
                if sure:
                    rows.append(("protect:stale", f"Записам списку захищеного від агентів уже нічого не відповідає: {len(sure)}. Можливо, сутності перейменовано"))
        except Exception as e:                               # noqa: BLE001 — HA мовчить: лишаємо попереднє
            self.log.info("захист від агентів: стани для нагадування не прочитано: %r", e)
        self._remind = (now, rows)
        return out + rows

    def _note(self, **marks) -> None:
        """Дописати позначки нагадувань (не захист). Не вдалося — лишаються в пам'яті до наступного разу."""
        with self._lock:
            if self.broken or self.unsigned or self.lost:        # із нечитаними записами файл не чіпаємо: запис стер би їх
                self._data = dict(self._data, **marks)       # але в пам'яті відлік іде
                return
            data = dict(self._data, **marks)
            try:
                self._write(data)
            except OSError as e:
                self.log.info("захист від агентів: позначки нагадувань не записано: %r", e)
            self._data = data

    def summary(self) -> dict:
        """Коротко для майстра: без запиту до HA."""
        self._heal()
        with self._lock:
            return {"reviewed": self._data["reviewed"], "protected": len(self._data["patterns"]) + len(self._data["legacy"]),
                    "broken": self.broken or self.unsigned}

    # ---- зміна: лише людина у вікні ----
    def save(self, protect, release, actor: str, repair: bool = False, digest: str | None = None) -> dict:
        """protect — що додати (id або шаблони), release — що прибрати (точно ті записи, що в списку).
        Щоразу позначає перегляд: усі нинішні кандидати вважаються побаченими.
        Якщо файл списку не читається, потрібна явна згода почати заново (repair): зіпсований файл лишається копією.
        Якщо список змінено не через Mozok, та сама згода означає «я переглянув, приймаю таким»: записи з файла лишаються."""
        if not isinstance(protect, list) or not isinstance(release, list) or len(protect) + len(release) > MAX_PATTERNS:
            raise ProtectError("Очікуються два переліки: що захистити і з чого зняти захист.")
        self._heal(force=True)                               # може, файл уже читається — тоді це звичайне збереження
        if self.broken and repair is not True:
            raise ProtectError("Попередній список не прочитано. Щоб почати його заново, підтвердьте це у вікні Mozok.")
        if self.unsigned and repair is not True:
            raise ProtectError("Список змінено не через Mozok. Перегляньте його й підтвердьте у вікні Mozok, що приймаєте таким.")
        if self.unsigned and digest != self._digest():       # файл міг змінитись ще раз, уже після того, як власник його бачив
            raise ProtectError("Список на диску змінився, поки ви його переглядали. Перегляньте ще раз і підтвердьте.")
        add = sorted({clean_pattern(p) for p in protect})
        if not all(isinstance(p, str) for p in release):
            raise ProtectError("Очікуються два переліки: що захистити і з чого зняти захист.")
        drop = {p.strip().lower() for p in release}
        if set(add) & drop:
            raise ProtectError("Той самий запис не можна і додати, і прибрати.")
        try:
            states = self._fetch()
            seen = [c["id"] for c in candidates(states, self._own())[0]]            # лише показані: сховане за межею групи ще буде «новим»
            ids = [s["entity_id"] for s in states if isinstance(s, dict) and isinstance(s.get("entity_id"), str)] or None
        except Exception:                                    # noqa: BLE001 — HA не відповів: перегляд не позначаємо
            seen = ids = None
        with self._lock:
            was_broken, was_unsigned, kept = self.broken, self.unsigned, None
            good, odd = self._from_config() if was_broken or was_unsigned else ([], [])
            pats, legacy = {*self._data["patterns"], *good}, {*self._data["legacy"], *odd}
            missing = sorted(drop - pats - legacy)
            if missing:
                raise ProtectError(f"У списку немає запису «{_line(missing[0], 60)}».")
            had = {*self._data["patterns"], *self._data["legacy"]}
            pats, legacy = (pats | set(add)) - drop, legacy - drop
            added = sorted((pats | legacy) - had)            # разом із тим, що при відновленні взято з config.yaml
            if len(pats) + len(legacy) > MAX_PATTERNS:
                raise ProtectError(f"У списку може бути щонайбільше {MAX_PATTERNS} записів. Об'єднайте схожі шаблоном.")
            quiet = self._data["stale_ok"]
            if ids is not None:                              # про записи, які вже зараз нічому не відповідають, власник знає
                quiet = sorted(p for p in pats | legacy if not any(fnmatch.fnmatchcase(i, p) for i in ids))[:MAX_PATTERNS]
            data = {"patterns": sorted(pats), "legacy": sorted(legacy),
                    "seen": self._data["seen"] if seen is None else sorted({*self._data["seen"], *seen})[:5000],
                    "reviewed": self._data["reviewed"] if seen is None else round(self._now()),
                    "first": {} if seen is not None else self._data["first"], "stale_ok": quiet}
            try:
                if was_broken:                               # зіпсований файл не стираємо: з нього, можливо, ще щось видно
                    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(self._now()))
                    kept, n = self.path.with_name(f"{self.path.stem}.broken-{stamp}.json"), 1
                    while kept.exists():                     # дві спроби за секунду не затирають одна одну
                        n += 1
                        kept = self.path.with_name(f"{self.path.stem}.broken-{stamp}-{n}.json")
                    try:
                        kept.write_bytes(self.path.read_bytes())
                    except FileNotFoundError:                # файл уже хтось прибрав: копіювати нічого
                        kept = None
                self._write(data)
            except OSError as e:
                raise ProtectError(f"Список не записано на диск: {e}") from None
            self._data, self.broken, self.vanished, self.unsigned, self.lost = data, False, False, False, 0
            self._remind, self._stale_seen, self._remind_gap = None, set(), REMIND_EVERY      # нагадування вартового перерахувати одразу
            if drop:                                         # зняте має зникнути і з config.yaml, інакше старт переніс би його знову
                try:
                    raw = self.facade.config.get("ha.protected", [])
                    keep = [p for p in raw if not (isinstance(p, str) and p.strip().lower() in drop)] if isinstance(raw, list) else None
                    if keep is not None and len(keep) != len(raw):
                        self.facade.config.set("ha.protected", keep)
                except Exception as e:                       # noqa: BLE001
                    self.log.error("захист від агентів: запис не прибрано з config.yaml (%r) — після перезапуску він повернеться", e)
        return {"added": added, "removed": sorted(drop), "repaired": was_broken, "kept": kept.name if kept else None, "accepted": was_unsigned}


def register(reg, store: Protect) -> None:
    """Перевірка вартового: чи цілий список і чи не час його переглянути (AH-269)."""
    from .checks import Check
    reg.register(Check("protect", "Список захищеного від агентів", "ha", ("protect:",), "До списку захищеного зауважень немає",
                       lambda _wd, _mem, _auth: store.problems(),
                       "Чи читається список того, що агентам заборонено вмикати, чи не змінено його не через Mozok, чи не з'явились "
                       "нові небезпечні пристрої й чи не зникли сутності, на які він посилається."))

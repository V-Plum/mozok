"""Підказки до списку «Що небезпечно вмикати» (AH-256): які сутності показати власникові за їхніми назвами.

Лише підказка: нічого не захищає й нічого не знімає. Сам список і його печатка — у protect.py."""
from __future__ import annotations
import fnmatch
import re

from .snapshot import _line

PER_GROUP = 80                 # кандидатів однієї групи у вікні; решта — числом
_ENTITY = re.compile(r"[a-z_][a-z0-9_]*\.[a-z0-9_]+")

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
_WHOLE = frozenset(("ups", "gas", "газ", "nfc", "кран", "lock", "oven", "gate", "pump", "плит", "door", "well", "iron", "grid", "honk", "ввід", "led", "ir"))
# Слово поруч, яке скасовує певні ключі (не всю назву): замок від дітей на розетці, мелодія сигналу, градус
# відкриття термоголовки, зарядка телефона. «Обігрівач у дитячій» лишається обігрівачем.
_ALARM = ("alarm", "siren", "сигналіз", "сирен", "тривог")
_CHARGE = ("charger", "charging", "зарядк", "зарядн")
_NOT = {"child": ("lock",), "ringtone": _ALARM, "volume": _ALARM, "melody": _ALARM, "мелодія": _ALARM, "sensitivity": _ALARM,
        "brightness": _ALARM + ("door", "gate", "garage"), "degree": ("valve", "клапан"), "bell": ("door", "двер"),
        "phone": _CHARGE, "usb": _CHARGE, "laptop": _CHARGE, "телефон": _CHARGE, "телефона": _CHARGE, "телефону": _CHARGE, "телефонів": _CHARGE,
        "ноутбук": _CHARGE, "ноутбука": _CHARGE}
# ---- налаштування замість дії (AH-357): «garage» у назві ще не робить запис камери чи індикатор вимикача небезпечним ----
# Сценарії, автоматизації й помічники людина робить сама: налаштувань пристрою серед них немає, їх не відсіваємо.
_MADE = frozenset(("script", "automation", "input_button", "input_boolean", "input_number", "input_select", "input_text"))
# Налаштування, яке видно з назви, навіть коли Home Assistant не каже, що це воно.
_SETTING = ("power on behavior", "power on behaviour", "power on state", "power outage memory", "multi click", "multiclick",
            "click mode", "indicator", "led", "status light", "sensitivity", "chime", "identify", "поведінка при", "поведінка після", "стан після",
            "індикатор", "чутлив", "ідентифік")
# Решта правил — лише для того, що підпало тільки під ворота чи замки: обігрівач, насос і морозильна камера в гаражі лишаються підказками.
_NEAR = {"gate", "lock"}
_MODE = ("operation mode", "operating mode", "режим роботи")
# Відомі перемикачі камер. Незнайоме слово лишає підказку: зайвий рядок дешевший за сховане реле.
_CAMERA = ("record", "snapshot", "detect", "motion", "hdr", "infrared", "ir", "night vision", "privacy", "overlay", "audio", "microphone", "autotrack",
           "ptz", "review", "contrast", "запис", "знімк", "детект", "виявлення рух", "датчик рух", "приватн", "мікрофон", "нічн бач", "нічн зйом")
# Те, чим камера, домофон чи реле справді щось відчиняє або вмикає: таке лишається підказкою.
_ACTS = ("relay", "open", "unlock", "lock", "strike", "siren", "output", "buzz", "release", "trigger", "pulse", "реле", "відчин", "відкр", "відмик",
         "відімк", "замок", "замк", "сирен", "вихід", "впуст", "імпульс")
_SPLIT = re.compile(r"[^0-9a-zа-яіїєґ']+")


def _words(text: str) -> list[str]:
    return [w for w in _SPLIT.split(str(text or "").lower().replace("ʼ", "'").replace("’", "'")) if w]


def _has(key: str, words: list[str]) -> bool:
    parts = re.split(r"[ _]", key)
    if len(parts) > 1:
        return any(all(words[i + j].startswith(p) for j, p in enumerate(parts)) for i in range(len(words) - len(parts) + 1))
    if key in _WHOLE:
        return any(w == key or (w.startswith(key) and len(w) == len(key) + 1) for w in words)
    return any(w.startswith(key) for w in words)


def _groups(entity_id: str, name: str = ""):
    """Усі групи, під які сутність підпадає за назвою. Домен має бути з тих, де служба щось фізично робить."""
    domain, _, obj = str(entity_id).lower().partition(".")
    if domain not in DOMAINS:
        return
    if domain == "water_heater":
        yield "heat"
    for part in (obj, name):                    # id і назва — окремо: слова з різних частин у сполуку не зливаються
        words = _words(part)
        if not words:
            continue
        cancel = {k for w in words for k in _NOT.get(w, ())}
        for gid, _title, keys in GROUPS:
            if any(k not in cancel and _has(k, words) for k in keys):
                yield gid


def group_of(entity_id: str, name: str = "") -> str | None:
    """Група, в якій сутність показуємо (перша з тих, під які вона підпадає), або None."""
    return next(_groups(entity_id, name), None)


def covered(entity_id: str, patterns) -> bool:
    eid = str(entity_id).lower()
    return any(fnmatch.fnmatchcase(eid, p) for p in patterns)


def _named(s) -> tuple[str, str, dict] | None:
    """(id, назва, атрибути) зі стану HA або None, коли це не стан сутності."""
    eid = s.get("entity_id") if isinstance(s, dict) else None
    if not isinstance(eid, str) or not _ENTITY.fullmatch(eid):
        return None
    attrs = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
    name = attrs.get("friendly_name")
    return eid, name if isinstance(name, str) else "", attrs


def settings_of(states: list[dict], registry: dict | None = None) -> set[str]:
    """Сутності, які за назвою підпали б під підказку, але є налаштуванням пристрою чи перемикачем камери.

    registry — реєстр із ha_tools._registry(): id → category, device. Без нього (HA не віддав) судимо лише
    за назвами."""
    registry, out = registry or {}, set()
    for eid, name, attrs in filter(None, map(_named, states or [])):
        groups = set(_groups(eid, name))
        if not groups or eid.split(".", 1)[0] in _MADE:
            continue
        reg = registry.get(eid) or {}
        # Слова з назви самого пристрою не рахуємо: «Motion gate» — це ще не датчик руху.
        device = _words(reg.get("device"))
        parts = [[w for w in _words(x) if w not in device] for x in (eid.split(".", 1)[1], name)]
        said = lambda keys: any(_has(k, words) for words in parts for k in keys)      # noqa: E731, B023
        # Названа, як сам пристрій, — його головна дія. Охорона — не камера: «датчики руху» там вмикають саму охорону.
        near, what = groups <= _NEAR and not (device and _words(name) == device), attrs.get("device_class")
        if (reg.get("category") in ("config", "diagnostic") or what == "identify" or said(_SETTING)
                or near and (what == "restart" or said(_MODE) or groups == {"gate"} and said(_CAMERA) and not said(_ACTS))):
            out.add(eid)
    return out


def candidates(states: list[dict], patterns=(), per_group: int | None = PER_GROUP, skip=()) -> tuple[list[dict], int]:
    """(сутності, які варто показати власникові, скільки ще не вмістилось). За групами, у групі за назвою.

    skip — налаштування (settings_of): їх не підказуємо. Відмічене людиною власним записом лишається на своєму місці."""
    order = {g[0]: i for i, g in enumerate(GROUPS)}
    exact = set(patterns)
    rows = []
    for eid, name, _attrs in filter(None, map(_named, states or [])):
        if eid in skip and eid not in exact:
            continue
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

"""«Що сталося б» до запиту дозволу (AH-232): наслідки дії словами, порахувані з чинного стану, без виконання.

Рядки додаються до запиту власникові й віддаються агентові інструментом `dry_run`. Лише читання й лише те, що видно
напевно: який стан зміниться, які автоматизації це може запустити, що саме зараз виконується. Не вдалося порахувати чи
Home Assistant відповідає довше за WAIT — рядків просто немає: запитові це не заважає, і вигадувати нічого. Чого не видно
напевно (рівень «на крок», служба не для цього пристрою, стан невідомий), того рядок не обіцяє.

Назви пристроїв і автоматизацій — чужий текст: у лапках, коротко й без знаків, якими можна вдати службовий текст чи
другу назву (`_nm`).
"""
from __future__ import annotations
import logging
import re
import threading
import time

from .snapshot import _line, within

log = logging.getLogger(__name__)
WAIT = 4.0
MAX_LINES = 14
MAX_ENTITIES = 8             # стільки рядків про окремі пристрої
MAX_RELATED = 10             # для стількох шукаємо автоматизації, які це зачепить
MAX_CONFIGS = 25
MAX_NAMES = 5
WAKES, PARTIAL = "Може запустити автоматизації: ", "Перевірено не всі автоматизації: їх чи пристроїв забагато."
_ON_OFF = {"on": "увімкнено", "off": "вимкнено"}
_PLAIN = ("light", "switch", "fan", "input_boolean", "siren", "humidifier", "group", "remote")      # стан — саме on чи off
_OFF_ONLY = ("climate", "media_player", "water_heater")      # вимкнений — off, а ввімкнений — режим, якого наперед не знаємо
_CAN_SWITCH = (*_PLAIN, *_OFF_ONLY, "cover", "vacuum")      # що homeassistant.turn_on/off взагалі вмикає
_STATELESS = ("script", "scene", "button", "input_button", "notify", "tts", "event")      # їхній стан — час останнього разу
# Завислий Home Assistant не має збирати потоки: зайнято — без рядків. Дії реєстру окремо: завислий опис у плагіні не
# має забрати пояснення в решти.
_SLOTS = {True: threading.BoundedSemaphore(2), False: threading.BoundedSemaphore(3)}


def effects(facade, tool: str, args: dict, wait: float = WAIT) -> list[str]:
    """Рядки про наслідки; порожньо — сказати нічого."""
    fn = _BY_TOOL.get(tool)
    if fn is None:
        return []
    slot = _SLOTS[tool == "action_run"]
    if not slot.acquire(blocking=False):
        log.info("наслідки %s не пораховано: попередні ще рахуються", tool)
        return []
    box: list[str] = []

    def run() -> str:
        try:
            got = fn(facade, args)
            box.extend([got] if isinstance(got, str) else got or [])
            return "ok"
        except Exception as e:           # noqa: BLE001 — пояснення не має завадити запитові, але слід лишає
            log.info("наслідки %s не пораховано: %r", tool, e)
            return ""
        finally:
            slot.release()
    return [x for x in (_line(x, 400) for x in box[:MAX_LINES]) if x] if within(run, wait) else []      # не встигло: наполовину зібраного не показуємо


def quiet(facade, args: dict, wait: float = WAIT) -> bool:
    """Чи служба нікого не розбудить: ні автоматизації, ні «перевірено не всі». Не встигли чи не змогли перевірити — False."""
    slot = _SLOTS[False]
    if not slot.acquire(blocking=False):
        return False
    box, blind = [], []

    def run() -> str:
        try:
            box.append(service(args["service"], args["entities"], args.get("data"), blind))
            return "ok"
        finally:
            slot.release()
    return within(run, wait) == "ok" and bool(box[0]) and not blind and not any(x.startswith((WAKES, PARTIAL)) for x in box[0])


def _nm(s: dict | str) -> str:
    """Чужа назва для рядка: без лапок і роздільників, якими з однієї назви можна зробити дві чи ціле твердження."""
    if isinstance(s, dict):
        s = (s.get("attributes") or {}).get("friendly_name") or s["entity_id"]
    return _line(re.sub("[«»“”„‟\"]", "'", str(s)).replace("·", "-"), 60)


def _state(now: str) -> str:
    """Стан для рядка: вільний текст (input_text, select) теж чужий."""
    return _ON_OFF.get(now) or _nm(now)[:40]


def _more(rows: list[str], cap: int = MAX_NAMES) -> str:
    rows = list(dict.fromkeys(rows))
    return ", ".join(rows[:cap]) + (f" і ще {len(rows) - cap}" if len(rows) > cap else "")


def _names(rows) -> str:
    return _more([f"«{_nm(x)}»" for x in rows])


def _at(ts) -> str:
    return time.strftime("%d.%m %H:%M", time.localtime(ts))


# ---- Home Assistant ----
def _want(kind: str, dom: str, verb: str, now: str, data: dict) -> str | None:
    """Стан, який матиме пристрій: on, off або None — наперед не скажеш."""
    if verb not in ("turn_on", "turn_off", "toggle") or dom not in (kind, "homeassistant"):
        return None
    if kind not in _PLAIN:
        return "off" if kind in _OFF_ONLY and verb == "turn_off" else None
    want = {"turn_on": "on", "turn_off": "off"}.get(verb) or {"on": "off", "off": "on"}.get(now)
    if want == "on":
        if any(k.startswith("brightness_step") for k in data):
            return None
        for k in ("brightness", "brightness_pct", "percentage"):
            if k in data:                        # нульовий рівень вимикає, хоч служба й «увімкнути»
                try:
                    want = "off" if float(data[k]) <= 0 else want
                except (TypeError, ValueError):
                    return None
    return want


def _leaves(rows: dict, eid: str) -> list[str]:
    """Пристрої групи, доступні зараз, разом із тими, що в групах усередині неї; не група — порожньо."""
    out, seen, todo = [], {eid}, [eid]
    while todo:
        kids = (rows[todo.pop()].get("attributes") or {}).get("entity_id") or []
        for m in kids if isinstance(kids, (list, tuple)) else []:
            if isinstance(m, str) and m in rows and m not in seen:
                seen.add(m)
                if isinstance((rows[m].get("attributes") or {}).get("entity_id"), (list, tuple)):
                    todo.append(m)
                elif rows[m].get("state") != "unavailable":
                    out.append(m)
    return out


def service(srv: str, ids: list[str], data: dict | None = None, blind: list | None = None) -> list[str]:
    """Наслідки служби Home Assistant для названих сутностей. blind — сюди йде те, про що Home Assistant не відповів: рядка про це немає."""
    blind = [] if blind is None else blind
    from . import ha_tools as ht
    data = data or {}
    rows = {s["entity_id"]: s for s in ht._states()}
    dom, verb = srv.split(".", 1)
    out, moved, scripts = [], {}, []
    if dom == "script" and srv in rows:
        ids, verb = [srv, *ids], "turn_on"
    flip = verb in ("turn_on", "turn_off", "toggle")
    todo = list(ids)
    for eid in todo:                             # росте: скрипти й автоматизації з груп — окремими рядками, як названі прямо
        s = rows.get(eid)
        if s is None:
            blind.append(eid)
            continue
        kind, now, name = eid.split(".")[0], str(s.get("state")), _nm(s)
        if now == "unavailable":
            out.append(f"«{name}» зараз недоступний для Home Assistant: команда, ймовірно, не подіє.")
        elif kind == "automation":
            if verb == "trigger":
                out.append(f"Автоматизація «{name}» виконається зараз.")
            elif now == "on" and verb in ("turn_off", "toggle"):
                out.append(f"Автоматизація «{name}» більше не спрацьовуватиме.")
            elif now == "off" and verb in ("turn_on", "toggle"):
                out.append(f"Автоматизація «{name}» почне спрацьовувати.")
        elif kind == "script":
            if now == "on" and verb in ("turn_off", "toggle"):
                out.append(f"Скрипт «{name}» зараз виконується, його буде зупинено.")
            elif verb in ("turn_on", "toggle"):
                scripts.append(eid)
        elif kind not in _STATELESS:
            want, seen = _want(kind, dom, verb, now, data), _state(now)
            # Група «увімкнена», коли ввімкнено хоч одне, тож дивимось на кожен пристрій у ній (і в групах усередині).
            leaves = _leaves(rows, eid)
            runs = [m for m in leaves if m.split(".")[0] in ("script", "automation")] if flip else []
            todo += [m for m in runs if m not in todo]
            each = {"on": "turn_off", "off": "turn_on"}.get(now, verb) if verb == "toggle" and kind != "group" else verb      # група ламп перемикається вся разом, за власним станом
            inner = {m: _want(m.split(".")[0], m.split(".")[0] if dom == kind else dom, each, str(rows[m].get("state")), data)
                     for m in leaves if not flip or m.split(".")[0] in _CAN_SWITCH}
            rest = {m: w for m, w in inner.items() if w is None or rows[m].get("state") != w}
            sure = [m for m, w in rest.items() if w is not None]
            if kind == "group" and verb == "toggle" or rest and not sure or leaves and not inner or runs and not sure:
                want = None                      # кожен перемкнеться окремо або стан після команди наперед невідомий
            if now == "unknown":
                out.append(f"«{name}»: стан зараз невідомий.")
            elif want is None:
                out.append(f"«{name}»: зараз {seen}.")
            elif sure:
                out.append(f"«{name}»: у групі {'увімкнеться' if want == 'on' else 'вимкнеться'}: {len(sure)} з {len(inner)}.")
            elif now == want:
                out.append(f"«{name}»: уже {_ON_OFF[want]}" + ("; зміняться лише параметри." if data and want == "on" else ", нічого не зміниться."))
            else:
                out.append(f"«{name}»: зараз {seen}, стане {_ON_OFF[want]}.")
            if now == want and not rest or dom == "homeassistant" and not (flip and kind in _CAN_SWITCH):
                continue                         # не зміниться або homeassistant.* цьому виду нічого не робить
            if now != want:
                moved[eid] = want
            for m, w in rest.items():
                moved.setdefault(m, w)
    if len(out) > MAX_ENTITIES:
        out = out[:MAX_ENTITIES] + [f"І ще пристроїв: {len(out) - MAX_ENTITIES}."]
    if scripts:
        got = ht._ws(*[{"type": "script/config", "entity_id": e} for e in scripts[:MAX_RELATED]])
        calls = [x for r in got if isinstance(r, dict) for x in _calls((r.get("config") or {}).get("sequence"))]
        if calls:
            out.append(f"Скрипт викличе: {_more(calls, 8)}.")
    woken, partial = _woken(ht, rows, moved, blind)
    if woken:
        out.append(f"{WAKES}{_names(woken)}.")
    if partial:
        out.append(PARTIAL)
    return out


def _calls(node) -> list[str]:
    """Служби, які викличе послідовність дій. Лише кроки: дані кроку (кнопки сповіщення теж мають «action») — не виклики.
    Служба з шаблону наперед невідома — «{{…}}»."""
    if isinstance(node, list):
        return [x for n in node for x in _calls(n)]
    if not isinstance(node, dict) or node.get("enabled") is False:
        return []
    own, out = node.get("action", node.get("service")), []
    if isinstance(own, str):
        own = own.strip().lower()
        out.append(own if re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", own) else "{{…}}")
    elif isinstance(node.get("scene"), str):
        out.append(_line(node["scene"], 60))
    elif node.get("device_id") and node.get("type") and "condition" not in node and "trigger" not in node:
        out.append(_line(f"{node.get('domain')}.{node['type']}", 60))
    for k in ("sequence", "then", "else", "default", "parallel", "choose", "repeat"):
        out += _calls(node.get(k))
    return out


def _woken(ht, rows: dict, moved: dict, blind: list) -> tuple[list[str], bool]:
    """(увімкнені автоматизації, у яких зміна цих сутностей — тригер; чи перевірено не все). Умов не враховано, тому «може»."""
    asked = list(moved)[:MAX_RELATED]
    if not asked:
        return [], False
    reg = ht._registry()
    devs = list(dict.fromkeys(d for d in ((reg.get(e) or {}).get("device_id") for e in asked) if d))      # тригери «пристрій» шукаються окремо
    rel = ht._ws(*[{"type": "search/related", "item_type": "entity", "item_id": e} for e in asked],
                 *[{"type": "search/related", "item_type": "device", "item_id": d} for d in devs])
    blind += [1 for r in rel if not isinstance(r, dict)]
    autos = list(dict.fromkeys(a for r in rel if isinstance(r, dict) for a in r.get("automation") or [] if (rows.get(a) or {}).get("state") == "on"))
    partial = len(moved) > len(asked) or len(autos) > MAX_CONFIGS
    autos = autos[:MAX_CONFIGS]
    out = []
    for a, r in zip(autos, ht._ws(*[{"type": "automation/config", "entity_id": a} for a in autos]) if autos else []):
        cfg = (r.get("config") if isinstance(r, dict) else None) or {}
        if not cfg:
            blind.append(a)
        flat = [t for t in _flat(cfg.get("triggers", cfg.get("trigger"))) if t.get("enabled") is not False]
        if any(_fits(ht, t, e, reg.get(e) or {}, str(rows[e].get("state")), moved[e]) for t in flat for e in asked):
            out.append(_nm(rows[a]))
    return out, partial


def _fits(ht, t: dict, eid: str, reg: dict, old: str, new: str | None) -> bool:
    """Чи може перехід сутності old → new (None — невідомо куди) спрацювати цей тригер."""
    what = str(t.get("trigger") or t.get("platform") or "")
    if what == "template":
        return eid in str(t.get("value_template"))
    aim = t.get("target") if isinstance(t.get("target"), dict) else {}
    if not (eid in ht._entity_fields(t) or reg.get("reg_id") and t.get("entity_id") == reg["reg_id"]
            or reg.get("device_id") and reg["device_id"] in _many(aim.get("device_id")) or reg.get("area_id") and reg["area_id"] in _many(aim.get("area_id"))):
        return False
    side = str(t.get("type") or "") if what == "device" else what.rsplit(".", 1)[-1]
    if side in ("turned_on", "turned_off"):
        return new is None or new == side[7:]
    if what == "numeric_state":
        return new is None or bool(t.get("attribute"))
    if what != "state" or t.get("attribute"):
        return True
    return (t.get("from") is None or old in _many(t["from"])) and ("not_from" not in t or old not in _many(t["not_from"])) and (
        new is None or (t.get("to") is None or new in _many(t["to"])) and ("not_to" not in t or new not in _many(t["not_to"])))


def _many(x) -> list[str]:
    return [] if x is None else [{True: "on", False: "off"}[v] if isinstance(v, bool) else str(v) for v in (x if isinstance(x, list) else [x])]


def _flat(tr) -> list[dict]:
    out = []
    for t in tr if isinstance(tr, list) else [tr]:
        if isinstance(t, dict):
            out += _flat(t["triggers"]) if "triggers" in t else [t]
    return out


def _ha_call(_f, a: dict) -> list[str]:
    return service(a["service"], a["entities"], a.get("data"))


def _restart(_f, a: dict) -> list[str]:
    """Перезапуск: що саме зараз працює й обірветься; скільки сутностей зникне на цей час."""
    from . import ha_tools as ht
    kind = a.get("kind", "core")
    if kind == "entry":
        ents = ht._ws({"type": "config/entity_registry/list"})[0] or []
        n = sum(1 for e in ents if e.get("config_entry_id") == a.get("target") and not e.get("disabled_by"))
        return [f"На цей час стануть недоступні сутності: {n}."] if n else []
    if kind != "core":
        return []
    rows = ht._states()
    if not rows:                                 # не прочитали: «нічого не виконується» було б вигадкою
        return []
    busy = [_nm(s) for s in rows if s["entity_id"].split(".")[0] in ("automation", "script") and _current(s)]
    timers = [_nm(s) for s in rows if s["entity_id"].startswith("timer.") and s.get("state") == "active"]
    out = [f"Зараз виконуються, і перезапуск їх обірве: {_names(busy)}."] if busy else ["Жодна автоматизація чи скрипт зараз не виконується."]
    return out + ([f"Йдуть таймери: {_names(timers)}."] if timers else [])


def _current(s: dict) -> bool:
    n = (s.get("attributes") or {}).get("current")
    return isinstance(n, int) and n > 0


# ---- Mozok ----
def _job_row(f, jid: str) -> dict:
    return next((j for j in f.jobs.list() if j["id"] == jid), {})


def _job_run(f, a: dict) -> list[str]:
    j = _job_row(f, a["id"])
    out = []
    if j.get("running"):
        out.append("Це завдання саме зараз виконується.")
    if j.get("kind") == "service" and j.get("alive"):
        out.append("Служба працює: її буде перезапущено.")
    elif j.get("last"):
        ms = j.get("last_ms")
        took = f", тривало {max(1, round(ms / 1000))} с" if isinstance(ms, (int, float)) and ms > 0 else ""
        out.append(f"Востаннє запускалось {_at(j['last'])}{took}" + (
            "." if j.get("paused") else ": успішно." if j.get("state") == "ok" else ": невдало." if j.get("state") == "warn" else ": підсумок невідомий."))      # на паузі стан — про паузу, а не про запуск
    return out


def _job_pause(f, a: dict) -> list[str]:
    nxt = _job_row(f, a["id"]).get("next") if a.get("paused") else None
    return [f"Найближчий запуск, якого не буде: {_at(nxt)}."] if nxt else []


def _check_set(f, a: dict) -> list[str]:
    if a.get("enabled"):
        return []
    from . import state as state_mod
    seen = any(i.get("check") == a["id"] and i.get("state") in ("warn", "crit") for g in state_mod.build(f).get("groups") or [] for i in g.get("items") or [])
    return ["Зараз ця перевірка бачить проблему: після паузи про неї ніхто не нагадає."] if seen else []


def _mute(f, a: dict) -> list[str]:
    from . import state as state_mod
    n = state_mod.build(f).get("problems") if a.get("minutes") is not None else 0
    return [f"Проблем у домі зараз: {n}."] if n else []


def _agent_send(f, a: dict) -> list[str]:
    s = next((s for s in f.agents.describe()["sessions"] if s["id"] == a.get("session")), None) or {}
    return ["Ця сесія саме працює: текст потрапить у її хід."] if (s.get("status") or {}).get("working") else []


def _action(f, a: dict) -> list[str]:
    return f.actions.preview(a["id"], a.get("params") or {})


_BY_TOOL = {"ha_call": _ha_call, "restart": _restart, "job_run": _job_run, "job_pause": _job_pause,
            "check_set": _check_set, "notifications_mute": _mute, "agent_send": _agent_send, "action_run": _action}

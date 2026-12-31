"""«Що сталося б» до запиту дозволу (AH-232): наслідки дії словами, порахувані з чинного стану, без виконання.

Рядки додаються до запиту власникові й віддаються агентові інструментом `dry_run`. Лише читання й лише те, що видно
напевно: який стан зміниться, які автоматизації це може запустити, що саме зараз виконується. Не вдалося порахувати чи
Home Assistant відповідає довше за WAIT — рядків просто немає: запитові це не заважає, і вигадувати нічого.

Назви пристроїв і автоматизацій — чужий текст: кожна в один рядок, коротка й без знаків, якими можна вдати службовий текст.
"""
from __future__ import annotations
import time

from .snapshot import _line, within

WAIT = 4.0
MAX_ENTITIES = 8             # стільки рядків про окремі пристрої
MAX_RELATED = 5              # для стількох шукаємо автоматизації, які це зачепить
MAX_CONFIGS = 25
MAX_NAMES = 5
_ON_OFF = {"on": "увімкнено", "off": "вимкнено"}
_DEAD = ("unavailable", "unknown")


def effects(facade, tool: str, args: dict, wait: float = WAIT) -> list[str]:
    """Рядки про наслідки; порожньо — сказати нічого."""
    fn = _BY_TOOL.get(tool)
    if fn is None:
        return []
    box: list[str] = []

    def run() -> str:
        box.extend(fn(facade, args))
        return "ok"
    return [str(x)[:400] for x in box] if within(run, wait) else []      # не встигло: наполовину зібраного не показуємо


def _names(rows, cap: int = MAX_NAMES) -> str:
    rows = list(dict.fromkeys(_line(x, 60) for x in rows))
    return ", ".join(rows[:cap]) + (f" і ще {len(rows) - cap}" if len(rows) > cap else "")


def _at(ts) -> str:
    return time.strftime("%d.%m %H:%M", time.localtime(ts))


# ---- Home Assistant ----
def service(srv: str, ids: list[str], data: dict | None = None) -> list[str]:
    """Наслідки служби Home Assistant для названих сутностей."""
    from . import ha_tools as ht
    rows = {s["entity_id"]: s for s in ht._states()}
    verb = srv.split(".", 1)[-1]
    out, moved = [], {}
    if srv.startswith("script.") and srv in rows:
        ids = [srv, *ids]
        verb = "turn_on"
    for eid in ids:
        s = rows.get(eid)
        if s is None:
            continue
        kind, now, name = eid.split(".")[0], str(s.get("state")), _line(ht._name(s), 60)
        if now in _DEAD:
            out.append(f"«{name}» зараз недоступний для Home Assistant: команда, ймовірно, не подіє.")
            continue
        if kind == "automation":
            if verb == "turn_off" and now == "on":
                out.append(f"Автоматизація «{name}» більше не спрацьовуватиме.")
            elif verb == "trigger":
                out.append(f"Автоматизація «{name}» виконається зараз.")
            continue
        if kind in ("script", "scene", "button", "input_button"):
            continue                             # їхній стан — час останнього запуску: «стане» про них не скажеш
        want = {"turn_on": "on", "turn_off": "off"}.get(verb) or ({"on": "off", "off": "on"}.get(now) if verb == "toggle" else None)
        if want is None or now not in _ON_OFF and want == "on":
            out.append(f"«{name}»: зараз {_line(_ON_OFF.get(now, now), 40)}.")
            moved[eid] = None
        elif now == want:
            out.append(f"«{name}»: уже {_ON_OFF[want]}" + ("; зміняться лише параметри." if data else ", нічого не зміниться."))
        else:
            out.append(f"«{name}»: зараз {_line(_ON_OFF.get(now, now), 40)}, стане {_ON_OFF[want]}.")
            moved[eid] = want
    if len(out) > MAX_ENTITIES:
        out = out[:MAX_ENTITIES] + [f"І ще пристроїв: {len(out) - MAX_ENTITIES}."]
    scripts = [e for e in ids if e.startswith("script.") and e in rows and verb in ("turn_on", "toggle")]
    if scripts:
        got = ht._ws(*[{"type": "script/config", "entity_id": e} for e in scripts[:MAX_RELATED]])
        calls = [x for r in got if isinstance(r, dict) for x in ht._services(r.get("config"))]
        if calls:
            out.append(f"Скрипт викличе: {_names(calls)}.")
    woken = _woken(ht, rows, moved)
    if woken:
        out.append(f"Може запустити автоматизації: {_names(woken)}.")
    return out


def _woken(ht, rows: dict, moved: dict) -> list[str]:
    """Увімкнені автоматизації, у яких зміна цих сутностей — тригер. Умов не враховано, тому «може»."""
    asked = list(moved)[:MAX_RELATED]
    if not asked:
        return []
    rel = ht._ws(*[{"type": "search/related", "item_type": "entity", "item_id": e} for e in asked])
    autos = list(dict.fromkeys(a for r in rel if isinstance(r, dict) for a in r.get("automation") or [] if (rows.get(a) or {}).get("state") == "on"))[:MAX_CONFIGS]
    if not autos:
        return []
    out = []
    for a, r in zip(autos, ht._ws(*[{"type": "automation/config", "entity_id": a} for a in autos])):
        cfg = (r.get("config") if isinstance(r, dict) else None) or {}
        for t in _flat(cfg.get("triggers", cfg.get("trigger"))):
            hit = [e for e in ht._entity_fields(t) if e in asked]
            to = t.get("to")
            to = None if to is None else [_word(x) for x in (to if isinstance(to, list) else [to])]
            if t.get("enabled") is not False and any(moved[e] is None or to is None or moved[e] in to for e in hit):
                out.append(ht._name(rows[a]))
                break
    return out


def _word(x) -> str:
    return {True: "on", False: "off"}[x] if isinstance(x, bool) else str(x)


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
    busy = [ht._name(s) for s in rows if s["entity_id"].split(".")[0] in ("automation", "script") and _current(s)]
    timers = [ht._name(s) for s in rows if s["entity_id"].startswith("timer.") and s.get("state") == "active"]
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
        out.append(f"Востаннє запускалось {_at(j['last'])}{took}: " + ("успішно." if j.get("state") == "ok" else "невдало." if j.get("state") == "warn" else "підсумок невідомий."))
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

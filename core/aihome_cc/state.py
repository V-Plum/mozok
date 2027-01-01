"""Стан системи для інтерфейсу й агентів: групи → елементи стану (API v1).

Збирається з того, що двигуни вже віддають у фасад. Кожен елемент має сталий id, стан
(ok | warn | crit | unknown), назву, пояснення й перелік дій, які можуть допомогти.
Перевірки вартового беруться з реєстру (checks.py): кожна дає один рядок «усе гаразд» або
по рядку на проблему; перевірка на паузі показується, але на стан групи не впливає.
"""
from __future__ import annotations
import time

from .approval_origin import named
from .checks import GROUPS
from .extensions import ext
from .jobs import STARTUP_GRACE

_RANK = {"ok": 0, "unknown": 1, "warn": 2, "crit": 3}

ENGINE_TITLES = {
    "watchdog": "Вартовий",
    "collector": "Колектор подій",
    "assistant": "Нагляд за помічником",
    "jobs": "Завдання й пастки",
    "radio": "Zigbee, Thread і MQTT",
    "network": "Мережа",
}

def worst(states) -> str:
    out = "ok"
    for s in states:
        if _RANK.get(s, 1) > _RANK[out]:
            out = s
    return out


def _item(id, title, state, detail="", actions=(), check=None, paused=False):
    return {"id": id, "title": title, "state": state, "detail": detail, "actions": list(actions),
            "check": check, "paused": paused}


def _group(id, title, items, metrics=()):
    live = [i["state"] for i in items if not i["paused"]]
    return {"id": id, "title": title, "state": worst(live) if live else "unknown",
            "items": items, "metrics": list(metrics)}


def check_items(reg, results: dict, problems: dict) -> dict[str, list]:
    """Рядки огляду з реєстру перевірок: група → елементи."""
    out: dict[str, list] = {}
    for c in reg.all():
        res = results.get(c.id) or {}
        mine = {k: v for k, v in problems.items() if k.startswith(c.prefixes)}
        at = f"перевірено о {_hhmm(res.get('ran_at'))}" if res.get("ran_at") else ""
        cid = "check:" + c.id
        if not reg.enabled(c.id):
            items = [_item(cid, f"{c.title}: на паузі", "unknown", "не перевіряється, поки не ввімкнете",
                           check=c.id, paused=True)]
        elif c.rows is not None:         # перевірка з живим двигуном (AH-180): порожньо — цього в домі немає
            items = [_item(x["id"], x["title"], x["state"], x["detail"],
                           ["watchdog.run_now"] if x["state"] == "warn" else (), check=c.id) for x in c.rows()]
        elif mine:
            items = [_item(k, msg, "warn", f"{c.title} · {at}" if at else c.title,
                           ["watchdog.run_now"], check=c.id) for k, msg in mine.items()]
        elif res.get("status") == "ok":
            items = [_item(cid, c.ok_text, "ok", at, check=c.id)]
        elif res.get("status") == "error":
            items = [_item(cid, f"{c.title}: перевірка не вдалась", "unknown",
                           res.get("error") or "", ["watchdog.run_now"], check=c.id)]
        elif res.get("status") == "skipped":
            items = [_item(cid, f"{c.title}: не перевіряється", "unknown",
                           "вартовий у режимі спостереження", check=c.id)]
        else:
            items = [_item(cid, f"{c.title}: ще не перевірено", "unknown", check=c.id)]
        out.setdefault(c.group, []).extend(items)
    return out


def _hhmm(ts) -> str:
    return str(ts)[11:16] if ts else ""


def job_items(reg) -> list:
    """Огляд показує лише збої завдань; увесь перелік — на сторінці «Завдання»."""
    if reg is None:
        return [_item("jobs:off", "Завдання вимкнено", "unknown")]
    jobs = reg.list()
    if reg.blind:                     # чиї паузи, невідомо, тож ядро нічого й не запускає: «без збоїв» було б неправдою
        return [_item("jobs:blind", "Стан завдань не читається", "warn", "файл зайнятий: доки він не звільниться, за розкладом нічого не запускається")]
    lost = [_item("jobs:lost", "Завдання на паузі: їхній стан було зіпсовано", "warn", "перегляньте їх на сторінці «Завдання»")] if reg.lost else []
    bad = [j for j in jobs if j["state"] == "warn" and j["watch"]]
    if bad or lost:
        return lost + [_item("job:" + j["id"], f"{j['title']}: збій", "warn", j["result"]) for j in bad]
    active = sum(1 for j in jobs if not j["paused"])
    return [_item("jobs:ok", "Завдання відпрацьовують без збоїв", "ok", f"активних: {active}")]


def _incident(facade) -> dict | None:
    inc = getattr(facade, "incidents", None)
    try:
        return inc.current() if inc is not None else None
    except Exception:                 # noqa: BLE001 — облік інцидентів не має зірвати огляд
        return None


def _helper_item(tel: dict, warming: bool) -> dict | None:
    """Рядок помічника: під власним наглядачем дому (extensions.helper) або під вбудованим; None — помічника немає."""
    if ext.helper is not None:
        name, t = ext.helper.name, tel.get(ext.helper.engine) or {}
        up, age = t.get("alive"), t.get("heartbeat_age_min")
        # «Запускається» каже сам наглядач (щойно піднімав сесію) або ще не було жодної перевірки.
        held = bool(t.get("paused")) and not up
        start = not up and not held and (bool(t.get("launching")) or (warming and up is None))
        return _item("agents:jarvis",
                     f"{name} працює" if up else f"{name} на паузі" if held else f"{name} запускається" if start else
                     f"{name} не запущений" if up is False else f"{name}: ще не перевірено",
                     "ok" if up else "unknown" if held or start else "warn" if up is False else "unknown",
                     "файл аварійної паузи на місці" if held else
                     f"остання дія {round(age)} хв тому" if age is not None and not start else "")
    t = tel.get("assistant") or {}
    if not t.get("configured"):
        return None
    up = t.get("alive")
    late = not up and not t.get("paused") and not t.get("error") and warming
    return _item("agents:jarvis", f"{t['name']} працює" if up else f"{t['name']} запускається" if late else f"{t['name']} не запущений",
                 "ok" if up or t.get("paused") else "unknown" if late else "warn", t.get("error") or "")


def build(facade) -> dict:
    status = facade.status()
    tel = facade.telemetry()
    wd = tel.get("watchdog") or {}
    problems = wd.get("problems") or {}

    by_group = check_items(facade.checks, wd.get("checks") or {}, problems)
    # Проблема без власника в реєстрі (новий ключ у watchdog.py) не має загубитись.
    for key, msg in problems.items():
        if facade.checks.owner(key) is None:
            by_group.setdefault("ha", []).append(_item(key, msg, "warn", key, ["watchdog.run_now"]))

    checked = f"перевірено о {_hhmm(wd.get('checked_at'))}" if wd.get("checked_at") else ""
    reach = wd.get("ha_reachable")
    ha = [_item("ha:reachable",
                "Home Assistant відповідає" if reach else
                "Home Assistant не відповідає" if reach is False else "Home Assistant ще не перевірено",
                "ok" if reach else "crit" if reach is False else "unknown",
                checked, ["watchdog.run_now"])]
    if wd.get("not_configured"):
        ha = [_item("ha:setup", "Home Assistant не під'єднано", "unknown", "під'єднайте його в налаштуваннях")]
    elif wd.get("login_refused"):
        ha = [_item("ha:login", "Home Assistant не приймає вхід Mozok", "crit", wd["login_refused"])]
    try:                              # після оновлень інтеграцій HA працює на старому коді, доки його не перезапустять (AH-267)
        wants = facade.updates.restart_wanted() if reach and getattr(facade, "updates", None) else []
    except Exception:                 # noqa: BLE001 — перелік оновлень не має зірвати огляд
        wants = []
    if wants:
        names = ", ".join(w["name"] for w in wants[:4]) + (f" і ще {len(wants) - 4}" if len(wants) > 4 else "")
        ha.append(_item("ha:restart", "Home Assistant чекає на перезапуск", "warn", f"після оновлення: {names}"))
    plugins = getattr(facade, "plugins", None)
    for gid, rows in (plugins.items(tel) if plugins else {}).items():
        by_group.setdefault(gid, []).extend(rows)
    ha += by_group.get("ha", [])
    try:                              # прогін саме перезапускає Home Assistant: що через це мовчить — не проблема (AH-290)
        hold = facade.ops.settling() if getattr(facade, "ops", None) is not None else None
    except Exception:                 # noqa: BLE001 — прогони не мають зірвати огляд
        hold = None
    if hold and ha and ha[0]["id"] == "ha:reachable" and ha[0]["state"] != "ok":
        ha[0] = _item("ha:reachable", hold["title"], "unknown", "")

    # Одразу після старту ядра те, що ще не піднялось, — «запускається», а не проблема.
    up_s = status.get("uptime_sec")
    warming = up_s is not None and up_s < STARTUP_GRACE
    helper = _helper_item(tel, warming)

    col = tel.get("collector") or {}
    engines = []
    for name, e in (status.get("engines") or {}).items():
        h = e.get("health")
        engines.append(_item(
            "engine:" + name, ENGINE_TITLES.get(name, name),
            "ok" if h == "ok" else "crit" if h == "error" else "unknown",
            e.get("last_error") or (f"останній запуск о {_hhmm(e.get('last_run'))}"
                                    if e.get("last_run") else "працює постійно")))
    data = []
    if col:
        live = col.get("live")
        held = col.get("paused")
        wait = not live and not held and warming
        data.append(_item("collector:stream",
                          "Колектор на паузі" if held else "Колектор отримує події" if live else
                          "Колектор запускається" if wait else "Колектор не отримує подій",
                          "ok" if live and not held else "unknown" if wait else "warn",
                          f"записано {col.get('written', 0)} з {col.get('events_in', 0)} подій, "
                          f"розривів {col.get('gaps', 0)}", ["collector.restart"] if col.get("pid") else ()))

    groups = [
        *[_group(gid, title, ha if gid == "ha" else by_group.get(gid, []))
          for gid, title in GROUPS.items() if gid == "ha" or by_group.get(gid)],
        _group("jobs", "Завдання", job_items(facade.jobs) + [
            _item(p["id"], p["title"], "warn", p["detail"]) for p in (facade.errands.problems() if getattr(facade, "errands", None) else [])]),
        *([_group("agents", "Агенти", [helper])] if helper else []),
        *([_group("data", "Дані", data,
               [{"label": "подій/с", "value": round(float(col["in_per_sec"]), 1)}]
               if col.get("in_per_sec") is not None else ())] if data else []),
        _group("core", "Ядро", engines + (plugins.problems() if plugins else []) + _protect_row(facade, reach)),
    ]
    if hold:                          # усе, що залежить від Home Assistant, під час його перезапуску — «чекаю», а не «проблема»
        groups = [g if g["id"] in HOLD_FREE else _held(g) for g in groups]
    mute_until = facade.mute_until()
    overall = worst(g["state"] for g in groups)
    n_problems = sum(1 for g in groups for i in g["items"] if i["state"] in ("warn", "crit"))
    if getattr(facade, "vitals", None) is not None:      # стрічка стану за добу (AH-173)
        facade.vitals.note_health(overall, n_problems)
    approvals = named(facade, facade.gateway.approvals.pending()) if getattr(facade, "gateway", None) else []
    box = inbox(facade, groups, approvals)
    return {
        "state": overall,
        "problems": n_problems,
        "groups": groups,
        "core": {"uptime_sec": status.get("uptime_sec")},
        "mute": {"active": mute_until is not None, "until": mute_until},
        # запити агентів, що чекають рішення власника (AH-164)
        "approvals": approvals,
        "inbox": box,
        "hold": hold,                                                   # AH-290: «Home Assistant перезапускається» — заголовок огляду
        "incident": _incident(facade),                                  # AH-202: відкритий інцидент, якщо є
        "adapt": facade.adapt.section("overview") if getattr(facade, "adapt", None) is not None else None,      # AH-197: порядок карток, спільний для всіх вікон
        "badges": badges(facade, groups, box, wants, bool(reach)),      # AH-273: що варто побачити в кожному розділі
        "at": time.time(),
    }


# Групи, яким перезапуск Home Assistant не заважає: їхні проблеми видно й у «тихому вікні» (AH-290).
HOLD_FREE = frozenset({"jobs", "agents", "core", "backups", "pc", "network"})
HELD = "чекаю, доки Home Assistant запуститься"


def _held(group: dict) -> dict:
    """Картка огляду на час перезапуску Home Assistant: її проблеми стають «чекаю» — без тривоги, бейджа й рядка у «Вхідних»."""
    # Список захищеного до перезапуску HA стосунку не має: його зміну не через Mozok видно завжди.
    items = [dict(i, state="unknown", detail=HELD, held=True)
             if i["state"] in ("warn", "crit") and not i.get("paused") and not str(i["id"]).startswith("protect") else i
             for i in group["items"]]
    return _group(group["id"], group["title"], items, group.get("metrics") or ()) if any(i.get("held") for i in items) else group


# Група огляду → розділ, де її проблему розбирають. Решта груп (HA, камери, живлення, радіо, комп'ютер) мають лише «Огляд».
BADGE_PAGE = {"jobs": "jobs", "backups": "backups", "network": "network", "data": "data", "agents": "agents"}
_LEVELS = ("info", "warn", "crit")


def badges(facade, groups: list, box: list, restart_wanted=(), reach: bool = True) -> dict:
    """Бейджі розділів (AH-273): {розділ: {"n": скільки подій, "level": info|warn|crit}}.

    Число — скільки в розділі такого, що власникові варто побачити; рівень — найважча з цих подій: «crit» — щось
    не працює, «warn» — потребує уваги чи рішення, «info» — просто нове. Розділ без подій у відповідь не входить.
    Усе береться з уже порахованого огляду й кешів. Перелік оновлень, коли він застарів, перечитується у фоні (не
    частіше, ніж раз на хвилину) і лише поки Home Assistant досяжний (reach): до недосяжного заради бейджа не стукаємо."""
    seen: dict[str, list[str]] = {}

    def note(page: str, level: str, n: int = 1) -> None:
        if n > 0:
            seen.setdefault(page, []).extend([level] * n)

    for g in groups:
        for it in g["items"]:
            if it["state"] in ("warn", "crit") and not it.get("paused"):
                note("overview", it["state"])
                home = "agents" if str(it["id"]).startswith("errand:") else BADGE_PAGE.get(g["id"])      # доручення живуть в «Агентах»
                if home:
                    note(home, it["state"])
                if str(it["id"]).startswith("plugin:"):
                    note("settings", it["state"])
    for i in box:                                  # «Вхідні»: чекає на людину — увага; агент закінчив — просто нове
        if i["kind"] in ("ask", "approval"):
            note("inbox", "warn")
            if i["kind"] == "ask":                 # запит дозволу в розмові відповідають у самій розмові; схвалення — у «Вхідних»
                note("agents", "warn")
        elif i["kind"] == "board":                 # питання агента чекає на відповідь; пропозиція — просто нове
            note("inbox", "warn" if i["ask"] else "info")
            note("agents", "warn" if i["ask"] else "info")
        elif i["kind"] in ("done", "failed"):      # хід, зупинений межею витрат, теж чекає на рішення
            note("inbox", "warn" if i["kind"] == "failed" or i.get("budget") else "info")
        elif i["kind"] == "unknown":
            note("inbox", "warn")
    try:
        ups = facade.updates.waiting(warm=reach) if getattr(facade, "updates", None) else None
    except Exception:                              # noqa: BLE001 — бейдж не має зірвати огляд
        ups = None
    note("updates", "warn", ups or 0)
    note("updates", "warn", 1 if restart_wanted else 0)          # HA чекає перезапуску після оновлень (AH-267)
    protect = getattr(facade, "protect", None)
    try:
        checks = getattr(facade, "checks", None)
        if checks is not None and not checks.enabled("protect"):     # перевірку поставлено на паузу — бейдж теж мовчить
            protect = None
        for key, _text in (protect.known_problems() if protect is not None else []):
            note("settings", "crit" if key == "protect:list" else "warn")
    except Exception:                              # noqa: BLE001
        pass
    return {page: {"n": len(levels), "level": max(levels, key=_LEVELS.index)} for page, levels in seen.items()}


def _protect_row(facade, reach) -> list:
    """Зламаний чи змінений не через Mozok список захищеного — це не про Home Assistant: поки HA мовчить, вартовий своїх
    перевірок не веде, тож рядок показує саме ядро. Коли HA відповідає, про те саме каже перевірка «protect»."""
    store = getattr(facade, "protect", None)
    if reach or store is None or not (getattr(store, "broken", False) or getattr(store, "unsigned", False)):
        return []
    return [_item("protect:list", "Список захищеного від агентів змінено не через Mozok" if store.unsigned else
                  "Файл списку захищеного від агентів зник" if getattr(store, "vanished", False) else "Список захищеного від агентів не читається",
                  "crit", "перегляньте його в налаштуваннях")]


def trim(state: dict, level: str) -> dict:
    """Стан для пристрою з мережі без повного рівня (AH-257): без розмов агентів.

    Запити дозволу з розмов і завершені ходи несуть текст агента й назви розмов — це вже «розмови», яких пристрій
    не бачить. Запити агентів на схвалення лишаються рівню «дії» (він їх і схвалює) і видні «перегляду» як стан."""
    if level == "full":
        return state
    box = [_no_errand(i, "alert:errand:") for i in state.get("inbox") or [] if i.get("kind") in ("approval", "alert") or i.get("kind") == "unknown" and not str(i.get("action")).startswith("mcp.")]
    marks = {k: v for k, v in (state.get("badges") or {}).items() if k not in ("inbox", "agents")}
    waits = sum(1 for i in box if i["kind"] in ("approval", "unknown"))
    if waits:
        marks["inbox"] = {"n": waits, "level": "warn"}
    groups = [dict(g, items=[_no_errand(it, "errand:") for it in g.get("items") or []]) for g in state.get("groups") or []]
    return {**state, "inbox": box, "badges": marks, "approvals": slim_approvals(state.get("approvals"), level),
            **({"groups": groups} if "groups" in state else {})}


def _no_errand(item: dict, prefix: str) -> dict:
    """Назва доручення й примітка до нього — текст для агента: пристрій без повного рівня бачить лише сам факт."""
    if not str(item.get("id", "")).startswith(prefix):
        return item
    return dict(item, title="Доручення агентові не запустилось", detail="")


def slim_approvals(items, level: str):
    """Запити агентів на схвалення для пристрою без повного рівня (AH-257). «Перегляд» їх не вирішує, тож бачить лише
    назву й ціль; «дії» вирішує й бачить усе, крім тексту, який один агент шле іншому, другої думки зі словами агента й
    розмови, що просила (це вже розмови агентів)."""
    if level == "full" or not isinstance(items, list):
        return items
    out = []
    for a in items:
        a = {k: v for k, v in a.items() if k not in ("opinion", "chat", "also", "chat_title")}
        if level == "view" or a.get("tool") == "agent_send":
            a = {k: v for k, v in a.items() if k not in ("args", "shown_params", "rule", "summary", "result", "effects")}
        out.append(a)
    return out


def inbox(facade, groups: list, approvals: list) -> list[dict]:
    """Вхідна скринька (AH-209): усе, що чекає на людину, одним списком — спершу те, що блокує агента.

    Запити агентів на схвалення, запити дозволу в розмовах, завершені ходи, яких власник не бачив, і проблеми в домі.
    Назви розмов і текст агента — чужий вміст: ідуть у полях, яких переклад не чіпає."""
    out = [{"id": "approval:" + a["id"], "kind": "approval", "approval": a["id"], "since": a.get("created")} for a in approvals]
    chats = getattr(facade, "chats", None)
    talk = chats.inbox() if chats is not None else []
    rename = {"title": "name", "text": "body"}
    talk = [{rename.get(k, k): v for k, v in i.items()} for i in talk]
    out += [i for i in talk if i["kind"] == "ask"] + [i for i in talk if i["kind"] != "ask"]
    unknown = getattr(facade, "unknowns", None)                 # AH-270: дія, чий підсумок ніхто не бачив
    out += [{"id": "unknown:" + r["id"], "kind": "unknown", "action": r["action"], "since": r["ts"], "detail": r["text"]} for r in (unknown.rows() if unknown is not None else [])]
    board = getattr(facade, "board", None)
    out += board.inbox() if board is not None else []          # AH-234: питання агентів і пропозиції на дошці
    out += [{"id": "alert:" + it["id"], "kind": "alert", "state": it["state"], "title": it["title"], "detail": it.get("detail", ""),
             "group": g["id"]} for g in groups for it in g["items"] if it["state"] in ("warn", "crit") and not it.get("paused")]
    return out

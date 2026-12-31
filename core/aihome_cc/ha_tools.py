"""Home Assistant для агентів (AH-184): стани, історія, автоматизації — інструменти MCP `mozok_ha_*`.

Токен Home Assistant агентам не дається: вони бачать дім лише крізь ці інструменти.
Читання виконується одразу. Кожен запис (автоматизація, скрипт, сцена, виклик служби) — запит власнику, у якому видно
повний текст зміни. Перед записом стара версія лягає у `state\\ha_backups`; якщо Home Assistant її не завантажив,
Mozok повертає попередню.

Межі тримає ядро, а не текст скіла: замки, ворота, клапани, сигналізацію й сирени звідси не рухають узагалі —
ні викликом служби, ні через автоматизацію; те саме для сутностей, які власник відмітив у вікні Mozok
(«Що небезпечно вмикати», protect.py): їх не чіпають, а відмічені автоматизації, скрипти й сцени не переписують.
"""
from __future__ import annotations
import datetime
import difflib
import fnmatch
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse

import yaml

from . import eyes, ha_replay, paths
from .home import HomeError, link

BACKUPS = paths.STATE / "ha_backups"
KEEP_BACKUPS = 20
MAX_CONFIG = 40_000
KINDS = {"automation": "автоматизація", "script": "скрипт", "scene": "сцена"}

# Фізично небезпечне: агент не керує цим ніколи, навіть зі схваленням.
FORBIDDEN = frozenset(("lock", "alarm_control_panel", "valve", "cover", "siren", "lawn_mower"))
# Служби, які дозволено викликати (зі схваленням). Решта — система, консоль, сирий MQTT — агентам недоступна.
CALLABLE = frozenset(("light", "switch", "fan", "climate", "humidifier", "media_player", "scene", "script", "automation", "input_boolean",
                      "input_number", "input_select", "input_text", "input_datetime", "input_button", "number", "select", "button", "text",
                      "notify", "tts", "vacuum", "timer", "counter", "todo", "persistent_notification", "homeassistant", "remote", "water_heater"))
HA_SERVICES = frozenset(("turn_on", "turn_off", "toggle", "update_entity"))   # з домену homeassistant — лише ці
# Те саме в тілі автоматизації: ці служби обходять перевірку цілі або чіпають саму систему.
# Домени поза CALLABLE, служби яких агент може додати в тіло автоматизації: цілей-сутностей у них немає або вони нешкідливі.
BODY_EXTRA = frozenset(("logbook", "system_log", "telegram_bot", "datetime", "date", "time", "adaptive_lighting", "wled"))
READ_SERVICES = frozenset(("weather.get_forecasts", "calendar.get_events", "todo.get_items"))     # лише читають, відповідь — у змінну
_TEXT_ONLY = frozenset(("notify", "tts", "persistent_notification", "logbook", "system_log", "telegram_bot"))
BAD_SERVICES = ("shell_command.*", "python_script.*", "pyscript.*", "rest_command.*", "hassio.*", "mqtt.publish", "homeassistant.stop",
                "homeassistant.restart", "recorder.purge*", "recorder.disable", "backup.*", "zha.*", "zwave_js.*", "command_line.*")

MCP_TOOLS: dict[str, dict] = {
    "ha_states": {"read": True, "description": "Сутності Home Assistant: id, назва, стан, зона, коли змінилась. Фільтри: search (частини назви чи id), "
                                               "domain (light, sensor…), area, state. Без фільтрів — лічильники за доменами й зонами.",
                  "params": {"search": "string?", "domain": "string?", "area": "string?", "state": "string?", "limit": "integer?"}},
    "ha_entity": {"read": True, "description": "Одна сутність повністю: стан, атрибути, пристрій, зона, інтеграція й автоматизації та скрипти, де вона використана.",
                  "params": {"entity": "string"}},
    "ha_history": {"read": True, "description": "Зміни стану сутності за останні hours годин (типово 24, до 240): перелік змін, для чисел — мінімум, максимум, середнє.",
                   "params": {"entity": "string", "hours": "number?"}},
    "ha_template": {"read": True, "description": "Обчислити шаблон Jinja на живому Home Assistant. Нічого не змінює; так перевіряють умови до запису автоматизації.",
                    "params": {"template": "string"}},
    "ha_services": {"read": True, "description": "Служби домену з полями, які вони приймають, і чи можна викликати їх через ha_call.",
                    "params": {"domain": "string"}},
    "ha_configs": {"read": True, "description": "Автоматизації, скрипти або сцени (kind = automation|script|scene): id для ha_config_get, назва, чи увімкнено, "
                                                "останній запуск. problem — не завантажилась. Описане в YAML-пакетах тут видно, але ha_config_get його не віддасть: звідси не змінюється.",
                   "params": {"kind": "string", "search": "string?"}},
    "ha_config_get": {"read": True, "description": "Повний текст автоматизації, скрипта чи сцени. backups — попередні версії, збережені Mozok; version — показати одну з них.",
                      "params": {"kind": "string", "id": "string", "version": "string?"}},
    "ha_trace": {"read": True, "description": "Останні прогони автоматизації чи скрипта: коли, чим запущено, де зупинився, помилка. run_id — кроки одного прогону.",
                 "params": {"kind": "string", "id": "string", "run_id": "string?"}},
    "ha_log": {"read": True, "description": "Помилки й попередження з журналу Home Assistant, найновіші першими; search — фільтр за текстом чи інтеграцією.",
               "params": {"search": "string?", "limit": "integer?"}},
    "ha_config_check": {"read": True, "description": "Перевірити чернетку автоматизації, скрипта чи сцени, нічого не записуючи й не турбуючи власника: межі Mozok, "
                                                     "перевірка Home Assistant, застереження, зміни відносно чинного тексту і скільки разів тригери спрацювали б за останні 3 доби. "
                                                     "Параметри — як у ha_config_save.",
                        "params": {"kind": "string", "config": "object", "id": "string?"}},
    "ha_devices": {"read": True, "description": "Здоров'я пристроїв: батарейки (рівень, через скільки днів сяде, тип), що купити цього місяця, пристрої, що давно мовчать, "
                                                "слабкі ланки Zigbee. days порожнє — розряд непомітний, прогнозу немає.", "params": {}},
    "ha_changes": {"read": True, "description": "Журнал змін автоматизацій, скриптів і сцен: коли, що, хто (порожньо — поза Mozok). id — одна зміна з рядками «−/+». "
                                                "Повертає попередній текст лише власник у вікні.",
                   "params": {"search": "string?", "id": "string?"}},
    "ha_config_save": {"description": "Створити або змінити автоматизацію, скрипт чи сцену. config — повний текст об'єктом (alias, triggers, conditions, actions, mode). "
                                      "Без id створюється нова. Mozok перевіряє текст, показує власнику зміни, зберігає стару версію, записує й перевіряє, що "
                                      "завантажилось; якщо ні — повертає попередню.",
                       "params": {"kind": "string", "config": "object", "id": "string?"}},
    "ha_config_delete": {"description": "Видалити автоматизацію, скрипт чи сцену. Копія лишається в Mozok.", "params": {"kind": "string", "id": "string"}},
    "ha_call": {"description": "Викликати службу Home Assistant для названих сутностей (service = light.turn_on, entities через кому, data — поля служби).",
                "params": {"service": "string", "entities": "string?", "data": "object?"}},
}


class HaToolError(Exception):
    """Відмова з текстом для агента."""


class NotLoaded(HaToolError):
    """Home Assistant не завантажив записаний текст; попередній уже повернуто."""


class Refused(HaToolError):
    """Home Assistant відповів, але текст для редагування не віддав (наприклад, у automations.yaml є `!secret`)."""


class Stale(HaToolError):
    """Текст змінили, поки запис чекав: нічого не записано."""


class Unsure(HaToolError):
    """Home Assistant замовк посередині запису: що там зараз, невідомо."""


def _no(text: str):
    raise HaToolError(text)


def _api(method: str, path: str, body=None, timeout: float = 20):
    try:
        return link.request(method, path, body, timeout)
    except HomeError as e:
        raise HaToolError(str(e)) from None
    except urllib.error.HTTPError as e:
        try:
            text = str(json.loads(e.read()).get("message") or "")
        except Exception:                   # noqa: BLE001
            text = ""
        if e.code in (401, 403):
            _no("Home Assistant відмовив: токен Mozok не має прав адміністратора.")
        if e.code == 404:
            _no("Home Assistant такого не знає." + (f" {text}" if text else ""))
        _no(f"Home Assistant відхилив запит (код {e.code})." + (f" {text}" if text else ""))
    except HaToolError:
        raise
    except Exception:                       # noqa: BLE001
        _no("Home Assistant не відповідає.")


def _ws(*commands: dict) -> list:
    try:
        return link.ws(*commands)
    except HomeError as e:
        raise HaToolError(str(e)) from None
    except Exception:                       # noqa: BLE001
        _no("Home Assistant не відповідає.")


# ---- параметри ----
def _s(args: dict, key: str, optional: bool = False, limit: int = 300) -> str:
    v = args.get(key)
    if v is None and optional:
        return ""
    if not isinstance(v, str) or (not v.strip() and not optional) or len(v) > limit:
        _no(f"Параметр «{key}»: потрібен рядок до {limit} символів.")
    return v.strip()


def _n(args: dict, key: str, default, low, high):
    v = args.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        _no(f"Параметр «{key}»: потрібне число.")
    return max(low, min(v, high))


def _kind(args: dict) -> str:
    k = _s(args, "kind")
    if k not in KINDS:
        _no("Параметр «kind»: automation, script або scene.")
    return k


def _entity(v: str) -> str:
    v = v.strip().lower()
    if not re.fullmatch(r"[a-z_0-9]+\.[a-z0-9_]+", v):
        _no(f"«{v}» не схоже на id сутності. Знайдіть її через ha_states.")
    return v


# ---- реєстри: зони й пристрої ----
_REG: tuple[float, dict] | None = None
_SCOPE: tuple[dict, dict] = ({}, {})          # (зони: id → поверх і мітки, пристрої: id → зона й мітки) — разом із _REG
_TARGET_KEYS = ("entity_id", "area_id", "device_id", "label_id", "floor_id")
_DATA_ROUTES = frozenset(("script", "scene", "automation", "group"))      # служби, де сутність у data може стати ціллю
_TPL = re.compile(r"\{[{%]")
_EID = re.compile(r"[a-z_]+\.[a-z0-9_]+")


def _registry() -> dict:
    global _REG, _SCOPE
    if _REG and time.time() - _REG[0] < 60:
        return _REG[1]
    areas, devices, entities = _ws({"type": "config/area_registry/list"}, {"type": "config/device_registry/list"},
                                   {"type": "config/entity_registry/list"})
    names = {a["area_id"]: a["name"] for a in areas or []}
    devs = {d["id"]: d for d in devices or []}
    out = {}
    for e in entities or []:
        d = devs.get(e.get("device_id")) or {}
        out[e["entity_id"]] = {"area": names.get(e.get("area_id") or d.get("area_id")) or "", "platform": e.get("platform") or "",
                               "device": d.get("name_by_user") or d.get("name") or "", "model": d.get("model") or "",
                               "manufacturer": d.get("manufacturer") or "", "unique_id": e.get("unique_id"), "disabled": bool(e.get("disabled_by")), "reg_id": e.get("id"),
                               "device_id": e.get("device_id"), "area_id": e.get("area_id"), "labels": list(e.get("labels") or [])}
    _SCOPE = ({a["area_id"]: {"floor": a.get("floor_id"), "labels": set(a.get("labels") or [])} for a in areas or []},
              {i: {"area": d.get("area_id"), "labels": set(d.get("labels") or [])} for i, d in devs.items()})
    _REG = (time.time(), out)
    return out


def _states() -> list[dict]:
    rows = _api("GET", "/api/states", timeout=30)
    return rows if isinstance(rows, list) else []


def _name(s: dict) -> str:
    return (s.get("attributes") or {}).get("friendly_name") or s["entity_id"]


# ---- читання ----
def _read_states(args: dict) -> dict:
    words = _s(args, "search", True).lower().split()
    domain, area, state = _s(args, "domain", True).lower(), _s(args, "area", True).lower(), _s(args, "state", True).lower()
    limit = int(_n(args, "limit", 60, 1, 300))
    rows, reg = _states(), _registry()
    if not (words or domain or area or state):
        by_d, by_a = {}, {}
        for s in rows:
            d = s["entity_id"].split(".")[0]
            by_d[d] = by_d.get(d, 0) + 1
            a = (reg.get(s["entity_id"]) or {}).get("area") or "без зони"
            by_a[a] = by_a.get(a, 0) + 1
        top = lambda x: dict(sorted(x.items(), key=lambda p: -p[1]))
        return {"total": len(rows), "domains": top(by_d), "areas": top(by_a), "hint": "Звузьте: search, domain, area або state."}
    out = []
    for s in rows:
        eid, r = s["entity_id"], reg.get(s["entity_id"]) or {}
        hay = f"{eid} {_name(s)} {r.get('area', '')} {r.get('device', '')}".lower()
        if ((not domain or eid.startswith(domain + ".")) and (not area or area == (r.get("area") or "").lower())
                and (not state or s["state"].lower() == state) and all(w in hay for w in words)):
            row = {"id": eid, "name": _name(s), "state": s["state"], "area": r.get("area") or "", "changed": s.get("last_changed")}
            if (s.get("attributes") or {}).get("unit_of_measurement"):
                row["unit"] = s["attributes"]["unit_of_measurement"]
            out.append(row)
    return {"found": len(out), "entities": out[:limit]}


def _read_entity(args: dict) -> dict:
    eid = _entity(_s(args, "entity"))
    s = next((s for s in _states() if s["entity_id"] == eid), None)
    r = _registry().get(eid) or {}
    if s is None:
        if r:
            _no(f"Сутність {eid} є в реєстрі, але стану не має: її вимкнено або інтеграція не завантажилась.")
        _no(f"Сутності {eid} немає. Пошук — ha_states.")
    rel = (_ws({"type": "search/related", "item_type": "entity", "item_id": eid}) or [None])[0] or {}
    attrs = {k: v for k, v in (s.get("attributes") or {}).items() if k not in ("access_token", "entity_picture")}
    return {"id": eid, "state": s["state"], "attributes": attrs, "changed": s.get("last_changed"), "updated": s.get("last_updated"),
            **{k: r.get(k) or "" for k in ("area", "device", "model", "manufacturer", "platform")},
            "used_in": {k: rel[k] for k in ("automation", "script", "scene", "group") if rel.get(k)}}


def _read_history(args: dict) -> dict:
    eid, hours = _entity(_s(args, "entity")), _n(args, "hours", 24, 0.1, 240)
    start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
    q = urllib.parse.urlencode({"filter_entity_id": eid, "minimal_response": "", "no_attributes": "",
                                "end_time": datetime.datetime.now(datetime.timezone.utc).isoformat()})
    rows = _api("GET", f"/api/history/period/{urllib.parse.quote(start.isoformat())}?{q}", timeout=60)
    items = (rows or [[]])[0] if rows else []
    out = {"entity": eid, "hours": hours, "changes": len(items)}
    if not items:
        out["note"] = "Записів немає: сутність не змінювалась, не пишеться в історію або її id інший."
        return out
    nums = []
    for x in items:
        try:
            nums.append(float(x["state"]))
        except (TypeError, ValueError):
            pass
    if len(nums) > len(items) / 2:
        out.update(min=min(nums), max=max(nums), mean=round(sum(nums) / len(nums), 3))
    keep = items if len(items) <= 120 else items[-120:]
    out["last"] = [[x.get("last_changed") or x.get("last_updated"), x["state"]] for x in keep]
    return out


def _read_template(args: dict) -> dict:
    return {"result": eyes.hide_keys(_api("POST", "/api/template", {"template": _s(args, "template", limit=8000)}))}


def _read_services(args: dict) -> dict:
    d = _s(args, "domain").lower()
    row = next((x for x in _api("GET", "/api/services") or [] if x["domain"] == d), None)
    if row is None:
        _no(f"Служб домену «{d}» немає.")
    out = {}
    for name, s in row["services"].items():
        fields = {}
        for k, f in (s.get("fields") or {}).items():
            for kk, ff in ((k, f),) if "fields" not in f else f["fields"].items():       # поля бувають зібрані в розділи
                fields[kk] = (("обов'язкове. " if ff.get("required") else "") + str(ff.get("description") or ff.get("name") or ""))[:160]
        out[f"{d}.{name}"] = {"description": str(s.get("description") or s.get("name") or "")[:200], "fields": fields,
                              "callable": _service_problem(f"{d}.{name}") is None}
    return {"services": out}


def _read_configs(args: dict) -> dict:
    kind, words = _kind(args), _s(args, "search", True).lower().split()
    reg, out = _registry(), []
    for s in _states():
        if not s["entity_id"].startswith(kind + "."):
            continue
        a = s.get("attributes") or {}
        if not all(w in f"{s['entity_id']} {_name(s)}".lower() for w in words):
            continue
        uid = (a.get("id") if kind != "script" else None) or (reg.get(s["entity_id"]) or {}).get("unique_id") or ""
        row = {"id": str(uid), "entity": s["entity_id"], "name": _name(s), "state": s["state"], "last_triggered": a.get("last_triggered")}
        if s["state"] == "unavailable":
            row["problem"] = "не завантажилась: дивіться ha_log"
        out.append(row)
    return {"kind": kind, "items": sorted(out, key=lambda x: x["name"].lower())}


def _config(kind: str, cid: str) -> dict | None:
    try:
        return link.request("GET", f"/api/config/{kind}/config/{urllib.parse.quote(cid, safe='')}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        if e.code in (401, 403):
            raise Refused("Home Assistant відмовив: токен Mozok не має прав адміністратора.")
        raise Refused(f"Home Assistant відхилив запит (код {e.code}).") from None
    except HomeError as e:
        raise HaToolError(str(e)) from None
    except Exception:                       # noqa: BLE001
        _no("Home Assistant не відповідає.")


def _cid(args: dict, optional: bool = False) -> str:
    v = _s(args, "id", optional)
    if v and not re.fullmatch(r"[A-Za-z0-9_\-]{1,120}", v):
        _no("Параметр «id»: беріть його з ha_configs.")
    return v


def _backup_dir(kind: str, cid: str):
    return BACKUPS / kind / cid


def _backups(kind: str, cid: str) -> list[str]:
    d = _backup_dir(kind, cid)
    return sorted((p.stem for p in d.glob("*.json")), reverse=True) if d.is_dir() else []


def _read_config(args: dict) -> dict:
    kind, cid, ver = _kind(args), _cid(args), _s(args, "version", True)
    have = _backups(kind, cid)
    if ver:
        if ver not in have:
            _no("Такої збереженої версії немає. Перелік — у backups.")
        return {"kind": kind, "id": cid, "version": ver, "config": json.loads((_backup_dir(kind, cid) / f"{ver}.json").read_text(encoding="utf-8"))}
    c = _config(kind, cid)
    if c is None:
        _no("Такого id немає або це описано в YAML і через Mozok не редагується. Перелік — ha_configs." +
            (f" Збережені версії видаленого: {', '.join(have[:5])}." if have else ""))
    return {"kind": kind, "id": cid, "config": c, "backups": have}


def _read_trace(args: dict) -> dict:
    kind, cid, run = _kind(args), _cid(args), _s(args, "run_id", True)
    if kind == "scene":
        _no("У сцен прогонів немає.")
    if run:
        t = _ws({"type": "trace/get", "domain": kind, "item_id": cid, "run_id": run})[0]
        if t is None:
            _no("Такого прогону немає: Home Assistant зберігає лише кілька останніх.")
        steps = []
        for path, rows in (t.get("trace") or {}).items():
            for r in rows:
                steps.append({k: v for k, v in (("path", path), ("at", r.get("timestamp")), ("result", r.get("result")), ("error", r.get("error"))) if v})
        steps.sort(key=lambda x: x.get("at") or "")
        text = json.dumps(steps, ensure_ascii=False)
        return {"run_id": run, "execution": t.get("script_execution"), "error": t.get("error"), "trigger": t.get("trigger"),
                "steps": steps if len(text) < 20_000 else steps[:15] + [{"note": f"…ще {len(steps) - 15}"}]}
    rows = _ws({"type": "trace/list", "domain": kind, "item_id": cid})[0]
    if rows is None:
        _no("Home Assistant не віддав прогони: токен Mozok має належати адміністраторові.")
    return {"runs": [{"run_id": r["run_id"], "start": (r.get("timestamp") or {}).get("start"), "trigger": r.get("trigger"), "execution": r.get("script_execution"),
                      "last_step": r.get("last_step"), "error": r.get("error")} for r in rows][::-1]}


def _read_log(args: dict) -> dict:
    words, limit = _s(args, "search", True).lower().split(), int(_n(args, "limit", 30, 1, 100))
    rows = _ws({"type": "system_log/list"})[0]
    if rows is None:
        _no("Home Assistant не віддав журнал: токен Mozok має належати адміністраторові.")
    out = []
    for r in rows:
        msg = " ".join(r["message"]) if isinstance(r.get("message"), list) else str(r.get("message"))
        if all(w in f"{r.get('name')} {msg}".lower() for w in words):
            out.append({"level": r.get("level"), "source": r.get("name"), "message": msg[:600], "count": r.get("count"),
                        "last": datetime.datetime.fromtimestamp(r.get("timestamp") or 0).isoformat(timespec="seconds"),
                        "exception": str(r.get("exception") or "")[-400:]})
    return {"found": len(out), "entries": sorted(out, key=lambda x: x["last"], reverse=True)[:limit]}


_READ = {"ha_states": _read_states, "ha_entity": _read_entity, "ha_history": _read_history, "ha_template": _read_template,
         "ha_services": _read_services, "ha_configs": _read_configs, "ha_config_get": _read_config, "ha_trace": _read_trace, "ha_log": _read_log}


def _read_check(facade, args: dict) -> dict:
    clean, _risk, title, target, summary = mcp_plan(facade, "ha_config_save", args)
    return {"ok": True, "what": f"{title} — {target}", "changes": summary, "note": "Нічого не записано. Щоб записати, викличте ha_config_save з тим самим текстом."}


def _read_changes(facade, args: dict) -> dict:
    from .ha_changes import ChangesError
    log = getattr(facade, "ha_changes", None)
    if log is None:
        _no("Журнал змін ще не працює.")
    rid = _s(args, "id", True)
    try:
        return {k: v for k, v in log.detail(rid).items() if k != "undo"} if rid else log.describe(_s(args, "search", True), 40)
    except ChangesError as e:
        raise HaToolError(str(e)) from None


def _span(days: float) -> str:
    return f"{days:g} доби" if days >= 2 else f"{max(1, round(days * 24))} год"


def _fires(cfg: dict) -> str:
    """Рядок для запиту: скільки разів тригери спрацювали б. Не порахувалось — порожньо: зміні це не заважає."""
    try:
        r = ha_replay.replay(link.request, cfg.get("triggers", cfg.get("trigger")), time.time())
    except Exception:                            # noqa: BLE001
        return ""
    if not r["counted"]:
        return ""
    text = f"За останні {_span(r['days'])} тригери спрацювали б разів: {r['times']} (умови не враховано)"
    if r["last"]:
        text += "; востаннє " + ", ".join(time.strftime("%d.%m %H:%M", time.localtime(t)) for t in r["last"][-3:])
    return text + "." + (f" Не пораховано: {', '.join(r['skipped'])}." if r["skipped"] else "")


def mcp_read(facade, tool: str, args: dict):
    if tool == "ha_config_check":
        return _read_check(facade, args)
    if tool == "ha_changes":
        return _read_changes(facade, args)
    if tool == "ha_devices":
        dev = getattr(facade, "device_health", None)
        if dev is None or dev.describe()["at"] is None:
            _no("Пристрої ще не перевірено: спробуйте за кілька хвилин.")
        return dev.describe()
    return _READ[tool](args)


# ---- межі ----
def _protected(facade) -> list[str]:
    """Що власник закрив від агентів: список із вікна Mozok (protect.py); записи `ha.protected` з config.yaml туди перенесено."""
    store = getattr(facade, "protect", None)
    if store is not None:
        return store.patterns()
    try:
        return [str(x).lower() for x in facade.config.get("ha.protected", []) or []]
    except Exception:                       # noqa: BLE001
        return []


def _entity_problem(eid: str, protected: list[str]) -> str | None:
    if eid.split(".")[0] in FORBIDDEN:
        return f"{eid}: замки, ворота, клапани, сигналізація й сирени агентам недоступні. Це робить людина в Home Assistant."
    if any(fnmatch.fnmatch(eid, p) for p in protected):
        return f"{eid}: цю сутність власник захистив від агентів."
    return None


def _service_problem(service: str) -> str | None:
    d, _, name = service.partition(".")
    if d in FORBIDDEN:
        return f"{service}: замки, ворота, клапани, сигналізація й сирени агентам недоступні. Це робить людина в Home Assistant."
    if d not in CALLABLE or (d == "homeassistant" and name not in HA_SERVICES):
        return f"{service}: ця служба агентам недоступна."
    return None


def _ids(v) -> list[str]:
    """Усе, що в тексті схоже на id сутності: рядок, список, через кому, усередині шаблону."""
    if isinstance(v, str):
        return re.findall(r"\b([a-z_]+\.[a-z0-9_]+)\b", v.lower())
    if isinstance(v, list):
        return [i for x in v for i in _ids(x)]
    if isinstance(v, dict):
        return [i for x in v.values() for i in _ids(x)]
    return []


def _flat(v) -> list[str]:
    """Значення цілі списком рядків: HA приймає і рядок, і список, і перелік через кому."""
    if isinstance(v, (list, tuple)):
        return [x for i in v for x in _flat(i)]
    return [x.strip() for x in v.split(",") if x.strip()] if isinstance(v, str) else []


def _strings(v) -> list[str]:
    if isinstance(v, (list, tuple)):
        return [x for i in v for x in _strings(i)]
    return [v] if isinstance(v, str) else []


def _reach(tgt: dict, domain: str | None) -> set[str]:
    """Сутності домену (None — будь-якого), до яких дійде служба з ціллю за зоною, поверхом, міткою чи пристроєм. Розв'язує так, як
    Home Assistant, але не вужче: зайва сутність у переліку — зайва перевірка, пропущена — відчинені ворота."""
    reg = _registry()
    areas, devs = _SCOPE
    labels, floors = set(_flat(tgt.get("label_id"))), set(_flat(tgt.get("floor_id")))
    a = set(_flat(tgt.get("area_id"))) | {i for i, x in areas.items() if x["floor"] in floors or x["labels"] & labels}
    d = set(_flat(tgt.get("device_id"))) | {i for i, x in devs.items() if x["area"] in a or x["labels"] & labels}
    return {eid for eid, r in reg.items() if (domain is None or eid.split(".")[0] == domain)
            and (r.get("device_id") in d or r.get("area_id") in a or labels & set(r.get("labels") or ()))}


def _dicts(node) -> list[dict]:
    if isinstance(node, dict):
        return [node] + [x for v in node.values() for x in _dicts(v)]
    return [x for v in node for x in _dicts(v)] if isinstance(node, list) else []


def _leaves(node) -> list:
    if isinstance(node, dict):
        return [x for v in node.values() for x in _leaves(v)]
    return [x for v in node for x in _leaves(v)] if isinstance(node, list) else [node]


def _nodes(node) -> list[str]:
    """Кожен вузол тексту рядком — щоб упізнати дію, яку людина написала раніше й агент не міняв."""
    if isinstance(node, dict):
        return [json.dumps(node, sort_keys=True, ensure_ascii=False, default=str)] + [x for v in node.values() for x in _nodes(v)]
    if isinstance(node, list):
        return [x for v in node for x in _nodes(v)]
    return []


def _run(service: str, eid: str = ""):
    """Як служба чіпає автоматизацію: запускає (True), вмикає («enable») чи ні те, ні те."""
    if service == "automation.trigger":
        return True
    general = service in ("homeassistant.turn_on", "homeassistant.toggle") and str(eid).strip().lower().startswith("automation.")
    return "enable" if general or service in ("automation.turn_on", "automation.toggle") else False


def _vars(node) -> list[str]:
    """Усі блоки змінних тексту — щоб помітити, що їх змінено."""
    if isinstance(node, dict):
        own = [json.dumps(v, sort_keys=True, ensure_ascii=False, default=str) for k, v in node.items() if k in ("variables", "trigger_variables", "for_each")]
        return sorted(own + [x for v in node.values() for x in _vars(v)])
    return sorted(x for v in node for x in _vars(v)) if isinstance(node, list) else []


class _Unseen(HaToolError):
    """Не небезпечне напевно, а невидиме: що саме зачепить дія, з тексту не видно."""


class Follow:
    """Пройти всередину викликаного: скрипт, сцена, група чи запущена автоматизація можуть відчинити замок, хоча
    назва служби невинна. Небезпечне → HaToolError; чого не видно — теж, крім того, що вже стояло в чинному тексті."""

    def __init__(self, protected: list[str], old=None):
        self.protected, self.seen, self._rows = protected, set(), None
        self.old = set(_ids(old)) if old else set()
        self.old_nodes = set(_nodes(old)) if old else set()
        self.budget, self.bad, self.tolerated = 60, {}, False     # tolerated — у тексті лишилась невидима дія, яку писала людина

    def was(self, node) -> bool:
        """Саме така дія вже стояла в чинному тексті."""
        return isinstance(node, dict) and _nodes(node)[0] in self.old_nodes

    def could(self, domain: str) -> bool:
        """Чи є серед закритого власником щось із цього домену."""
        if any("." in p and p.split(".")[0] == domain for p in self.protected):
            return True                           # запис може стосуватись і сутності, якої ще немає
        return any(e.split(".")[0] == domain and _entity_problem(e, self.protected) for e in self.rows())

    def rows(self) -> dict:
        if self._rows is None:
            self._rows = {s["entity_id"]: s for s in _states()}
        return self._rows

    def _blind(self, eid: str, notes: list[str], why: str) -> None:
        if eid not in self.old:
            _no(f"{eid}: {why}, тож не видно, чи не торкнеться замків або воріт. Це робить людина в Home Assistant.")
        notes.append(f"{eid}: {why}; у тексті це було раніше.")

    def __call__(self, eid: str, notes: list[str], run=False) -> None:
        key = (str(eid).strip().lower(), run)
        if key in self.bad:                       # удруге всередину не йдемо, але й «невидиме» не забуваємо
            raise _Unseen(self.bad[key])
        try:
            self._walk(eid, notes, run)
        except _Unseen as e:
            self.bad[key] = str(e)
            raise

    def _walk(self, eid: str, notes: list[str], run=False) -> None:
        """run: True — автоматизацію запускають; "enable" — вмикають (її дії перевіряються так само, але чого не
        видно — YAML, blueprint — лише застереження: вмикати власні автоматизації людини агентові можна)."""
        blind = self._blind if run != "enable" else (lambda e, n, why: n.append(f"{e}: {why}, тож не видно, що вона робитиме, коли її ввімкнуть."))
        eid = eid.strip().lower()
        why = _entity_problem(eid, self.protected)
        if why:
            _no(why)
        if (eid, run) in self.seen:
            return
        self.seen.add((eid, run))
        if len(self.seen) > self.budget:
            _no("Забагато вкладених викликів.")
        kind = eid.split(".")[0]
        s = self.rows().get(eid)
        members = ((s or {}).get("attributes") or {}).get("entity_id")
        if isinstance(members, (list, tuple)):                                  # група або сцена: усі її сутності
            self.budget += len(members)                                         # ширина — не глибина
            for m in members:
                self._member(eid, str(m), notes)
        elif kind == "scene" and s:
            self._blind(eid, notes, "склад цієї сцени Home Assistant не показує")
        if kind == "script" or (kind == "automation" and run):
            if not s:
                return                                                          # немає такої: скаже перевірка сутностей
            reg = (_registry().get(eid) or {}).get("unique_id")
            cid = str((s["attributes"].get("id") if kind == "automation" else None) or reg or eid.split(".")[1])
            cfg = _config(kind, cid)
            if cfg is None:
                blind(eid, notes, "описано в YAML")
            elif "use_blueprint" in cfg:
                blind(eid, notes, "дії задає шаблон (blueprint)")
            else:
                try:
                    scan(cfg.get("actions", cfg.get("action", cfg.get("sequence"))), self.protected, notes, frozenset(_services(cfg)), self)
                except _Unseen as e:              # вирішить той, хто викликає: чи стояла ця дія в тексті раніше
                    raise _Unseen(f"Усередині {eid}: {e}") from None
                except HaToolError as e:
                    _no(f"Усередині {eid}: {e}")

    def _member(self, eid: str, member: str, notes: list[str]) -> None:
        try:
            self(member, notes)
        except _Unseen:
            raise
        except HaToolError as e:
            _no(f"Усередині {eid}: {e}")


def _loose(data, protected: list[str]) -> None:
    """Сутності всередині data (scene.apply, scene.create) — ключі й значення."""
    if isinstance(data, dict):
        for k, v in data.items():
            for eid in _ids(str(k)):
                why = _entity_problem(eid, protected)
                if why:
                    _no(why)
            _loose(v, protected)
    elif isinstance(data, list):
        for x in data:
            _loose(x, protected)
    elif isinstance(data, str):
        for eid in _ids(data):
            why = _entity_problem(eid, protected)
            if why:
                _no(why)


_NOT_ACTIONS = ("condition", "conditions", "if", "while", "until", "wait_for_trigger", "wait_template", "trigger", "triggers")


def scan(node, protected: list[str], notes: list[str], had: frozenset = frozenset(), follow: "Follow | None" = None) -> None:
    """Пройти дії автоматизації. Небезпечне → HaToolError; неочевидне → рядок у notes для власника.
    had — служби, що вже були в чинному тексті: системну службу, яку написала людина, агент може лишити, але не додати."""
    follow = follow or Follow(protected)
    if isinstance(node, list):
        for x in node:
            scan(x, protected, notes, had, follow)
        return
    if not isinstance(node, dict):
        return
    if "service_template" in node:
        _no("service_template: назва служби шаблоном не дозволена — не видно, що саме виконається. Запишіть варіанти через choose.")
    if "condition" in node and not ({"action", "service", "then", "sequence"} & set(node)):
        return                              # сама умова: читати замок можна
    service = node.get("action", node.get("service"))
    if isinstance(service, str):
        if "{" in service:
            _no("Назва служби шаблоном не дозволена: не видно, що саме виконається. Запишіть варіанти через choose.")
        service = service.strip().lower()
        if service.split(".")[0] in FORBIDDEN:
            _no(_service_problem(service))
        if any(fnmatch.fnmatch(service, p) for p in BAD_SERVICES):
            if not follow.was(node):                  # лишити можна лише саму дію людини, без жодної зміни: та сама назва служби — не те саме
                _no(f"{service}: ця служба агентам недоступна й в автоматизації.")
            notes.append(f"{service}: була в тексті раніше.")
        domain = service.split(".")[0]
        if domain not in CALLABLE and domain not in BODY_EXTRA and service not in READ_SERVICES and not follow.was(node):
            _no(f"{service}: службу цього домену агент до автоматизації не додає — її ціль тут не перевірити. Це робить людина в Home Assistant.")
        old_node = follow.was(node)
        raw = [node.get("data"), node.get("data_template")]                   # data_template — давній запис data, діє так само
        data = {k: v for d in reversed(raw) if isinstance(d, dict) for k, v in d.items()}
        rest = {k: v for k, v in data.items() if k not in _TARGET_KEYS}
        tdict = node["target"] if isinstance(node.get("target"), dict) else {}
        tgt = {k: [src[k] for src in (tdict, node, data) if src.get(k) is not None] for k in _TARGET_KEYS}
        target = [node.get("target"), tgt, [d for d in raw if d is not None and not isinstance(d, dict)]]
        templated = bool(_TPL.search(json.dumps(target, ensure_ascii=False, default=str)))
        wide = any(_flat(tgt[k]) for k in _TARGET_KEYS[1:]) or bool(set(tdict) - {"entity_id"})
        foreign = domain not in CALLABLE          # служба інтеграції (nuki.lock_n_go): діє не на «свій» домен сутностей

        def go(eid: str) -> None:
            try:
                follow(eid, notes, run=_run(service, eid))
            except _Unseen as e:                  # невидиме лишається лише там, де його написала людина
                if not old_node:
                    raise
                follow.tolerated = True
                notes.append(f"{e} У тексті це було раніше.")

        def fan(eids: list[str], what: str) -> None:
            follow.budget += len(eids)            # ширина — не глибина: сто ламп у зоні не «вкладені виклики»
            for eid in eids:
                try:
                    go(eid)
                except _Unseen:
                    raise
                except HaToolError as e:
                    _no(f"{service} {what} {e}")

        if domain in _TEXT_ONLY or service in READ_SERVICES:
            pass                                  # сповіщення й записи в журнал: сутність там — лише згадка
        elif foreign and old_node:
            notes.append(f"{service}: служба інтеграції, її ціль тут не перевіряється; у тексті це було раніше.")
        else:
            for eid in _ids([node.get("target"), tgt["entity_id"], target[2]]):
                go(eid)
            plain = [p.strip() for v in _strings(tgt["entity_id"]) if not re.search(r"[{}%]", v) for p in v.split(",") if p.strip()]
            for v in plain:                       # редактор і HA приймають ще й номер сутності в реєстрі
                if v.lower() in ("all", "none") or _EID.fullmatch(v.lower()):
                    continue
                eid = next((e for e, r in _registry().items() if r.get("reg_id") == v), None)
                if not eid:
                    _no(f"{service}: «{v[:40]}» — не id сутності. Назвіть сутності поіменно.")
                go(eid)
            if any(v.lower() == "all" for v in plain):                         # «усі сутності домену»
                if domain == "homeassistant" or foreign:
                    _no(f"{service} для всіх сутностей зачепить і замки з воротами. Назвіть сутності або службу домену (light.turn_off).")
                fan(sorted(e for e in follow.rows() if e.split(".")[0] == domain), "для всіх сутностей домену зачепить і закрите.")
            if domain == "script" and service not in ("script.turn_on", "script.turn_off", "script.toggle", "script.reload"):
                go(service)
            if domain in _DATA_ROUTES:                                         # змінні скрипта, склад сцени чи групи: сутність у них стає ціллю
                _loose(rest, protected)
                if domain != "script" and _TPL.search(json.dumps(rest, ensure_ascii=False, default=str)):
                    if not old_node:
                        raise _Unseen(f"{service}: склад обчислює шаблон, тож не видно, чого він торкнеться. Назвіть сутності поіменно.")
                    follow.tolerated = True
                    notes.append(f"{service}: склад обчислює шаблон; у тексті це було раніше.")
            if (templated or wide) and service in ("script.turn_on", "script.toggle", "scene.turn_on", "automation.trigger"):
                _no(f"{service}: ціль має бути названа поіменно, інакше не видно, що запуститься.")
            if wide:
                if domain == "homeassistant":
                    _no(f"{service} для цілої зони чи пристрою зачепить і замки з воротами. Назвіть сутності або службу домену (light.turn_off).")
                if not templated:
                    fan(sorted(_reach(tgt, None if foreign else domain)), "діє на всю зону, мітку чи пристрій, а там є закрите.")
                notes.append(f"{service} діє на всю зону, мітку чи пристрій.")
            if templated:
                if domain == "homeassistant":
                    _no(f"{service} із ціллю-шаблоном не дозволено: не видно, чого торкнеться. Візьміть службу домену.")
                if foreign or follow.could(domain):
                    if not old_node:
                        raise _Unseen(f"{service}: ціль обчислює шаблон, а серед сутностей «{domain}» є закриті від агентів, тож не видно, "
                                      "чого вона торкнеться. Назвіть сутності поіменно.")
                    follow.tolerated = True
                notes.append(f"{service}: ціль обчислює шаблон.")
        if domain in ("button", "input_button"):
            notes.append(f"{service}: що саме робить кнопка, з назви не видно.")
    elif service is not None:
        _no("Поле action має бути рядком на кшталт light.turn_on.")
    if "scene" in node and isinstance(node["scene"], str):
        follow(node["scene"], notes)
    if isinstance(node.get("event"), str):
        notes.append(f"Подія «{node['event'][:60]}»: її можуть слухати інші автоматизації.")
    if "device_id" in node and "domain" in node:                              # дія пристрою з редактора
        dom = node["domain"]
        if not isinstance(dom, str):
            _no("Дія пристрою: поле domain має бути рядком.")
        if dom in FORBIDDEN:
            _no(f"Дія пристрою домену {dom}: агентам недоступна. Це робить людина в Home Assistant.")
        ref = str(node.get("entity_id") or "")
        if ref:                                                               # редактор пише не id сутності, а її номер у реєстрі
            eid = ref if "." in ref else next((e for e, r in _registry().items() if r.get("reg_id") == ref), None)
            if eid:
                follow(eid, notes)
            elif not follow.was(node):
                _no("Дія пристрою посилається на сутність, якої немає в реєстрі: не видно, чого вона торкнеться.")
            else:
                notes.append("Дія пристрою посилається на невідому сутність; у тексті це було раніше.")
        elif not follow.was(node):                                            # без сутності: команда самому пристрою
            if dom in ("mqtt", "zha", "zwave_js"):
                _no(f"Дія пристрою через {dom}: що саме вона зробить, звідси не видно. Це робить людина в Home Assistant.")
            for eid in sorted(_reach({"device_id": node.get("device_id")}, None)):
                why = _entity_problem(eid, protected)
                if why:
                    _no(f"Дія пристрою, на якому є закрите. {why}")
        if dom in ("mqtt", "zha", "zwave_js"):
            notes.append(f"Дія пристрою через {dom}.")
    for k, v in node.items():
        if k not in _NOT_ACTIONS and k not in ("data", "data_template", "target", "variables", "metadata", "event_data"):
            scan(v, protected, notes, had, follow)


def _bad_time(node, path: str = "") -> str | None:
    """Час без лапок у YAML стає числом секунд: 11:00:00 → 39600, і автоматизація мовчки вимикається."""
    if isinstance(node, dict):
        kind = node.get("trigger") or node.get("platform") or node.get("condition")
        if kind == "time":
            for k in ("at", "before", "after"):
                v = node.get(k)
                if any(isinstance(x, (int, float)) for x in (v if isinstance(v, list) else [v])):
                    return f"{path or 'time'}.{k}"
        node = list(node.items())
    elif isinstance(node, list):
        node = list(enumerate(node))
    else:
        return None
    for k, v in node:
        r = _bad_time(v, f"{path}.{k}".strip("."))
        if r:
            return r
    return None


def _dump(c) -> str:
    return yaml.safe_dump(c, allow_unicode=True, sort_keys=False, width=110).strip()


def _hash(c) -> str:
    return hashlib.sha256(json.dumps(c, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16] if c is not None else ""


def _services(node) -> list[str]:
    if isinstance(node, list):
        return [s for x in node for s in _services(x)]
    if not isinstance(node, dict):
        return []
    own = node.get("action", node.get("service"))
    return ([own.strip().lower()] if isinstance(own, str) else []) + [s for v in node.values() for s in _services(v)]


def _time_ok(cfg: dict) -> None:
    where = _bad_time(cfg)
    if where:
        _no(f"{where}: час має бути рядком «11:00:00». Без лапок YAML читає його як число секунд, і автоматизація не завантажиться.")


def _ha_accepts(triggers, conditions, actions) -> None:
    cmd = {"type": "validate_config", "actions": actions}
    if triggers:
        cmd["triggers"] = triggers
    if conditions:
        cmd["conditions"] = conditions
    res = _ws(cmd)[0]
    if isinstance(res, dict):
        bad = [f"{k}: {v.get('error')}" for k, v in res.items() if isinstance(v, dict) and v.get("valid") is False]
        if bad:
            _no("Home Assistant не приймає цей текст. " + "; ".join(bad))


def validate(kind: str, cfg: dict) -> None:
    """Чи прийме Home Assistant текст, який повертає власник (AH-205). Меж для агентів тут немає: діє людина."""
    if kind == "scene" or "use_blueprint" in cfg:
        return
    auto = kind == "automation"
    _time_ok(cfg)
    _ha_accepts(cfg.get("triggers", cfg.get("trigger")) if auto else None, cfg.get("conditions", cfg.get("condition")) if auto else None,
                cfg.get("actions", cfg.get("action")) if auto else cfg.get("sequence"))


def _check_config(facade, kind: str, cfg: dict, old: dict | None = None) -> list[str]:
    """Перевірити текст до того, як турбувати власника. Повертає застереження для нього. old — чинний текст."""
    notes, prot = [], _protected(facade)
    try:
        if len(json.dumps(cfg, ensure_ascii=False)) > MAX_CONFIG:
            _no("Текст завеликий.")
    except (TypeError, ValueError):
        _no("Текст має складатися зі звичайних значень JSON.")
    if kind == "scene":
        if not isinstance(cfg.get("entities"), dict) or not cfg.get("name"):
            _no("Сцені потрібні name й entities.")
        follow = Follow(prot, old)
        follow.budget += len(cfg["entities"])
        for eid in cfg["entities"]:               # і всередину: скрипт чи група у складі сцени
            follow(str(eid), notes)
        return notes
    if not str(cfg.get("alias") or "").strip():
        _no("Потрібна назва: поле alias.")
    if "use_blueprint" in cfg:
        found = set(_ids(cfg["use_blueprint"]))
        for d in _dicts(cfg["use_blueprint"]):    # вхід-ціль: зона, пристрій, мітка
            if any(_flat(d.get(k)) for k in _TARGET_KEYS[1:]):
                found |= _reach(d, None)
        for v in _strings(_leaves(cfg["use_blueprint"])):
            if re.fullmatch(r"[0-9a-f]{32}", v.strip()):                      # номер сутності чи пристрою в реєстрі
                found |= {e for e, r in _registry().items() if r.get("reg_id") == v.strip()} | _reach({"device_id": v.strip()}, None)
        for eid in sorted(found):
            why = _entity_problem(eid, prot)
            if why:
                _no(why)
        return ["Дії задає шаблон (blueprint): тут їх не видно."]
    actions = cfg.get("actions", cfg.get("action")) if kind == "automation" else cfg.get("sequence")
    triggers = cfg.get("triggers", cfg.get("trigger")) if kind == "automation" else None
    conditions = cfg.get("conditions", cfg.get("condition")) if kind == "automation" else None
    if not actions:
        _no("Немає дій: поле " + ("actions." if kind == "automation" else "sequence."))
    if kind == "automation" and not triggers:
        _no("Немає тригерів: поле triggers.")
    _time_ok(cfg)
    follow = Follow(prot, old)
    scan(actions, prot, notes, frozenset(_services(old or {})), follow)
    if follow.tolerated and _vars(cfg) != _vars(old or {}):
        _no("У тексті є дія, ціль якої обчислює шаблон (її написала людина), а змінні змінено: не видно, чого вона тепер торкнеться. "
            "Змінні в такому тексті міняє людина в Home Assistant.")
    _ha_accepts(triggers, conditions, actions)
    known = {s["entity_id"] for s in _states()} | set(_registry())
    domains = {e.split(".")[0] for e in known}
    lost = sorted({e for part in (triggers, conditions, actions) for e in _entity_fields(part) if e.split(".")[0] in domains and e not in known})
    before = set(_entity_fields(old or {}))
    if set(lost) & before:
        notes.append("Цих сутностей уже немає, але вони були в тексті раніше: " + ", ".join(sorted(set(lost) & before)[:10]))
    lost = [e for e in lost if e not in before]
    if lost:
        _no("Таких сутностей немає: " + ", ".join(lost[:10]) + ". Знайдіть справжні id через ha_states.")
    return list(dict.fromkeys(notes))


def _entity_fields(node) -> list[str]:
    """Лише значення полів entity_id: інший текст (шаблони, назви служб) сюди не потрапляє."""
    if isinstance(node, list):
        return [e for x in node for e in _entity_fields(x)]
    if not isinstance(node, dict):
        return []
    out = []
    for k, v in node.items():
        if k == "entity_id":
            for x in v if isinstance(v, list) else str(v).split(","):
                x = str(x).strip().lower()
                if re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", x):
                    out.append(x)
        else:
            out += _entity_fields(v)
    return out


# ---- план: що саме побачить власник ----
def _title(cfg: dict) -> str:
    return str(cfg.get("alias") or cfg.get("name") or "без назви")[:120]


def _slug(text: str) -> str:
    table = dict(zip("абвгґдежзиіїйклмнопрстуфхцчшщьюяє", "a b v h g d e zh z y i i i k l m n o p r s t u f kh ts ch sh shch _ iu ia ie".split()))
    s = "".join(table.get(c, c) for c in text.lower()).replace("_", " ")
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:60] or "script"


def mcp_plan(facade, tool: str, args: dict) -> tuple[dict, str, str, str, str]:
    """(чисті параметри, risk, назва, ціль, пояснення) — у тому вигляді, як їх чекає шлюз агентів."""
    if tool == "ha_call":
        return _plan_call(facade, args)
    kind, cid = _kind(args), _cid(args, optional=tool == "ha_config_save")
    _object_guard(facade, kind, cid)
    old = _config(kind, cid) if cid else None
    if tool == "ha_config_delete":
        if old is None:
            _no("Такого id немає або це описано в YAML. Перелік — ha_configs.")
        return ({"kind": kind, "id": cid, "base": _hash(old)}, "confirm", f"Видалити: {KINDS[kind]}", _title(old),
                "Копія лишиться в Mozok, її можна буде повернути.\n\n" + _dump(old))
    cfg = args.get("config")
    if not isinstance(cfg, dict) or not cfg:
        _no("Параметр «config»: потрібен об'єкт із повним текстом.")
    if cid and old is None and cid not in _deleted(kind):
        _no("Такого id немає або це описано в YAML. Перелік — ha_configs; щоб створити нову, не вказуйте id.")
    cfg = {k: v for k, v in cfg.items() if k != "id"}
    notes = _check_config(facade, kind, cfg, old)
    if not cid:
        cid = _slug(_title(cfg)) if kind == "script" else str(int(_hash(cfg), 16))[:13]      # той самий текст — той самий запит
        _object_guard(facade, kind, cid)                 # новий скрипт не може зайняти назву, закриту шаблоном
        if kind != "script" and _config(kind, cid) is not None:
            cid = str(int(time.time() * 1000))
        if kind == "script" and _config(kind, cid) is not None:
            _no(f"Скрипт «{cid}» уже є. Щоб змінити його, вкажіть id.")
    was = {k: v for k, v in (old or {}).items() if k != "id"} if old else None
    if was == cfg:
        _no("Змін немає: такий текст уже збережено.")
    warn = "".join(f"⚠ {n}\n" for n in notes)
    if was is None:
        body = _dump(cfg)
    else:
        diff = list(difflib.unified_diff(_dump(was).splitlines(), _dump(cfg).splitlines(), lineterm="", n=2))[2:]
        body = "\n".join(x for x in diff if not x.startswith("@@"))
    same = was is not None and was.get("triggers", was.get("trigger")) == cfg.get("triggers", cfg.get("trigger"))
    fires = "" if kind != "automation" or same or "use_blueprint" in cfg else _fires(cfg)
    if fires:
        warn += f"ⓘ {fires}\n"
    return ({"kind": kind, "id": cid, "config": cfg, "base": _hash(old)}, "confirm",
            f"{'Змінити' if was is not None else 'Створити'}: {KINDS[kind]}", _title(cfg), (warn + "\n" if warn else "") + body)


def _object_guard(facade, kind: str, cid: str | None) -> None:
    """Автоматизацію, скрипт чи сцену, яку власник закрив від агентів, не можна ні переписати, ні видалити (AH-256):
    інакше «не чіпати» обходилось би зміною її тригерів чи тіла."""
    if not cid:
        return
    prot = _protected(facade)
    if not prot:
        return
    ids = {f"{kind}.{cid}"} if kind == "script" else set()
    for s in _states():
        eid = s.get("entity_id") or ""
        if eid.startswith(kind + ".") and str((s.get("attributes") or {}).get("id") or "") == cid:
            ids.add(eid)
    try:                                         # перейменований скрипт, вимкнена в реєстрі автоматизація: станом їх не знайти
        reg = _registry()
    except HaToolError:
        raise
    except Exception:                            # noqa: BLE001 — не знаємо, чия це сутність: відмовити безпечніше
        _no("Home Assistant не відповів: не вдалося перевірити, чи власник не закрив це від агентів. Спробуйте пізніше.")
    for eid, r in reg.items():
        if eid.startswith(kind + ".") and str(r.get("unique_id") or "") == cid:
            ids.add(eid)
    for eid in sorted(ids):
        if any(fnmatch.fnmatch(eid, p) for p in prot):
            _no(f"{eid}: власник захистив це від агентів, тож і змінити чи видалити його агент не може. Це робить людина в Home Assistant.")


def _deleted(kind: str) -> set[str]:
    d = BACKUPS / kind
    return {p.name for p in d.iterdir()} if d.is_dir() else set()


def _plan_call(facade, args: dict) -> tuple[dict, str, str, str, str]:
    service = _s(args, "service").lower()
    if not re.fullmatch(r"[a-z_0-9]+\.[a-z0-9_]+", service):
        _no("Параметр «service»: домен.служба, наприклад light.turn_on.")
    why = _service_problem(service)
    if why:
        _no(why)
    data = args.get("data") or {}
    if not isinstance(data, dict):
        _no("Параметр «data»: потрібен об'єкт.")
    if {"entity_id", "area_id", "device_id", "label_id", "floor_id"} & set(data):
        _no("Цілі вказують лише в entities, поіменно.")
    if len(json.dumps(data, ensure_ascii=False)) > 4000:
        _no("Параметр «data» завеликий.")
    ids = [_entity(e) for e in _s(args, "entities", True, 2000).split(",") if e.strip()]
    domain = service.split(".")[0]
    if not ids and domain not in ("notify", "persistent_notification", "tts", "script"):
        _no("Вкажіть entities: сутності, на які діє служба.")
    if len(ids) > 25:
        _no("Забагато сутностей за раз: до 25.")
    names, prot = {s["entity_id"]: _name(s) for s in _states()}, _protected(facade)
    for eid in ids:
        why = _entity_problem(eid, prot)
        if why:
            _no(why)
        if eid not in names:
            _no(f"Сутності {eid} немає. Пошук — ha_states.")
        if domain != "homeassistant" and domain not in ("notify", "tts") and eid.split(".")[0] != domain:
            _no(f"{service} не діє на {eid}: домени різні.")
    notes: list[str] = []
    follow = Follow(prot)
    try:
        for eid in ids:
            follow(eid, notes, run=_run(service, eid))
        if domain == "script" and service not in ("script.turn_on", "script.turn_off", "script.toggle", "script.reload"):
            if service not in names:
                _no(f"Скрипту {service} немає. Перелік — ha_configs.")
            follow(service, notes)                                            # script.назва — і служба, і сутність
    except _Unseen as e:
        _no(str(e))
    if domain in _DATA_ROUTES:                                                # і змінні скрипта: сутність у них може стати ціллю
        _loose(data, prot)
    if domain in ("button", "input_button"):
        notes.append("Що саме робить кнопка, з назви не видно.")
    note = "".join(f"⚠ {n}\n" for n in dict.fromkeys(notes))
    summary = note + service + (("\n" + "\n".join(f"{names[e]} ({e})" for e in ids)) if ids else "") + ("\n\n" + _dump(data) if data else "")
    return {"service": service, "entities": ids, "data": data}, "confirm", "Виконати в Home Assistant", ", ".join(names[e] for e in ids[:4]) or service, summary


def call_problem(facade, service: str, ids: list[str], data: dict) -> str | None:
    """Чи не зачепить виклик служби те, що закрито від агентів, — напряму або всередині скрипта, сцени, групи,
    автоматизації. Для дій, які описано не тут (плагіни): перевіряється в момент виклику, бо список міняється."""
    service = str(service).strip().lower()
    ids = [str(e).strip().lower() for e in ids]
    odd = next((e for e in ids if not _EID.fullmatch(e)), None)
    if odd is not None:                          # «all», номер у реєстрі, шаблон: не видно, чого торкнеться
        return f"«{odd[:40]}»: дія має називати сутності поіменно."
    prot = _protected(facade)
    try:
        follow, notes = Follow(prot), []
        follow.budget += len(ids)
        for eid in ids:
            follow(eid, notes, run=_run(service, eid))
        if service.split(".")[0] == "script" and service not in ("script.turn_on", "script.turn_off", "script.toggle", "script.reload"):
            follow(service, notes)
        if service.split(".")[0] in _DATA_ROUTES:
            _loose({k: v for k, v in (data or {}).items() if k not in _TARGET_KEYS}, prot)
    except HaToolError as e:
        return str(e)
    except Exception as e:                       # noqa: BLE001 — Home Assistant не відповів: не знаємо, отже ні
        return f"Home Assistant не відповів, тож не видно, чи дія не зачепить закрите від агентів: {e!r}"[:300]
    return None


def mcp_rule(tool: str, clean: dict, title: str, target: str) -> dict | None:
    """Сталий дозвіл — лише для буденного: та сама служба на ті самі світло, медіа чи клімат. Тексти автоматизацій — щоразу."""
    if tool == "ha_call" and clean["entities"] and all(e.split(".")[0] in ("light", "media_player", "fan", "climate", "input_boolean") for e in clean["entities"]):
        return {"key": f"ha_call:{clean['service']}:{','.join(sorted(clean['entities']))}", "title": clean["service"], "target": target}
    return None


# ---- запис ----
def _save_backup(kind: str, cid: str, cfg: dict) -> str:
    d = _backup_dir(kind, cid)
    d.mkdir(parents=True, exist_ok=True)
    ver = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    (d / f"{ver}.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    for old in _backups(kind, cid)[KEEP_BACKUPS:]:
        (d / f"{old}.json").unlink(missing_ok=True)
    return ver


def _running(kind: str, eid: str) -> str | None:
    """Відбиток тексту, з яким автоматизація чи скрипт зараз працює; для сцен і мовчання — None."""
    if kind == "scene":
        return None
    r = _ws({"type": f"{kind}/config", "entity_id": eid})[0]
    cfg = r.get("config") if isinstance(r, dict) else None
    return _hash({k: v for k, v in cfg.items() if k != "id"}) if isinstance(cfg, dict) else None


def _entity_of(kind: str, cid: str) -> tuple[str, bool]:
    """(сутність, чи вимкнена в реєстрі) за id; скрипт могли перейменувати, тож спершу реєстр."""
    for eid, r in _registry().items():
        if eid.startswith(kind + ".") and str(r.get("unique_id") or "") == cid:
            return eid, bool(r.get("disabled"))
    return (f"script.{cid}" if kind == "script" else ""), False


def _loaded(kind: str, cid: str, wait: float, want: dict, was: str | None, sleep=time.sleep) -> str | None:
    """Чи Home Assistant працює вже з новим текстом: id сутності або None; досі зі старим, хоч сутність здорова, — Unsure. Він відповідає на запис раніше, ніж перечитає
    файл, тож сама наявність сутності нічого не доводить: чекаємо на новий текст (was — відбиток того, що діяв до запису)."""
    # Нової чи зламаної до того сутності немає й доти, доки Home Assistant перечитує файл: від хиби це не відрізнити, тож ждемо вдвічі довше.
    end, named = time.time() + wait * (2 if was is None else 1), _entity_of(kind, cid)
    if named[1]:                                 # вимкнена в реєстрі: не завантажується зовсім, перевіряти нічого
        return named[0]
    bad, end2 = 0, end + wait                    # здорова сутність зі старим текстом — радше довге перечитування, ніж хиба: чекаємо вдвічі довше
    while True:
        stale = None                             # важить лише останній погляд: до перечитування стара сутність завжди здорова
        for s in _states():
            eid = s["entity_id"]
            if not eid.startswith(kind + ".") or s["state"] == "unavailable" or str((s.get("attributes") or {}).get("id") or "") != cid and eid != named[0]:
                continue
            now = _running(kind, eid)
            if now is None or was is None or now != was or now == _hash({k: v for k, v in want.items() if k != "id"}):
                return eid
            stale = eid
        bad = 0 if stale else bad + 1            # двічі поспіль: під час самого перечитування сутність на мить зникає
        if time.time() >= end and (bad >= 2 or stale and "use_blueprint" in want):
            return stale                         # blueprint: видно лише розгорнутий текст, і не кожна зміна в ньому помітна
        if stale and time.time() >= end2:
            raise Unsure("Текст записано, але Home Assistant досі працює зі старим: можливо, він ще перечитує файл.")
        sleep(1)


def _path(kind: str, cid: str) -> str:
    return f"/api/config/{kind}/config/{urllib.parse.quote(cid, safe='')}"


def _same(kind: str, cid: str, old: dict | None) -> None:
    """Перед самим записом: чи текст досі той, з яким порівнювали. Запис чекає своєї черги, і за цей час його могли змінити."""
    if _hash(_config(kind, cid)) != _hash(old) and _hash(_bare(_config(kind, cid))) != _hash(_bare(old)):
        raise Stale("Поки запит чекав, текст змінили. Прочитайте його знову й повторіть зміну.")


def _bare(cfg: dict | None) -> dict | None:
    return None if cfg is None else {k: v for k, v in cfg.items() if k != "id"}


def put(kind: str, cid: str, cfg: dict, old: dict | None, wait: float = 12) -> str:
    """Записати текст: копія старого, запис, перевірка, що діє вже новий; ні — повернути, як було, і NotLoaded.
    Коли Home Assistant замовк посередині, так і каже (Unsure): чи записалось, невідомо."""
    ver = _save_backup(kind, cid, old) if old is not None else ""
    kept = f" Попередній текст збережено: версія {ver}." if ver else ""
    eid = _entity_of(kind, cid)[0] or next((s["entity_id"] for s in _states() if s["entity_id"].startswith(kind + ".") and str((s.get("attributes") or {}).get("id") or "") == cid), "")
    was = _running(kind, eid) if eid and old is not None else None
    _same(kind, cid, old)                        # останнє перед записом: усе повільне вже позаду
    try:
        _api("POST", _path(kind, cid), _bare(cfg))
    except HaToolError as e:
        try:
            now = _config(kind, cid)
        except HaToolError:
            raise Unsure("Home Assistant замовк під час запису: чи змінився текст, невідомо." + kept) from None
        if _hash(_bare(now)) != _hash(_bare(cfg)):
            raise e
    try:
        eid = _loaded(kind, cid, wait, cfg, was)
    except Unsure as e:
        raise Unsure(str(e) + kept) from None
    except HaToolError:
        raise Unsure("Текст записано, але Home Assistant замовк: чи він завантажився, невідомо." + kept) from None
    if eid is None:
        try:
            _api("POST", _path(kind, cid), _bare(old)) if old is not None else _api("DELETE", _path(kind, cid))
        except HaToolError as e:
            raise Unsure(f"Home Assistant не завантажив новий текст, і повернути попередній не вдалося. Зараз там новий.{kept} Причина: {e}") from None
        raise NotLoaded("Home Assistant записав текст, але не завантажив його. Попередній стан повернуто. Причина — у ha_log.")
    return eid


def remove(kind: str, cid: str, old: dict) -> str:
    """Видалити, лишивши копію; повертає її версію."""
    ver = _save_backup(kind, cid, old)
    _same(kind, cid, old)
    try:
        _api("DELETE", _path(kind, cid))
    except HaToolError as e:
        try:
            left = _config(kind, cid)
        except HaToolError:
            raise Unsure(f"Home Assistant замовк під час видалення: чи видалено, невідомо. Текст збережено: версія {ver}.") from None
        if left is not None:
            raise e
    return ver


def _signed(facade, kind: str, cid: str, actor: str, old: dict | None, new: dict | None, fn):
    """Запис із підписом у журналі змін Home Assistant (AH-205); без журналу — просто запис."""
    log = getattr(facade, "ha_changes", None)
    return log.write(kind, cid, actor, old, new, fn) if log is not None else fn()


def mcp_execute(facade, tool: str, args: dict, actor: str, wait: float = 12) -> str:
    if tool == "ha_call":
        clean = _plan_call(facade, {"service": args["service"], "entities": ",".join(args["entities"]), "data": args["data"]})[0]
        d, name = clean["service"].split(".")
        _api("POST", f"/api/services/{d}/{name}", {**clean["data"], **({"entity_id": clean["entities"]} if clean["entities"] else {})}, 30)
        time.sleep(1)
        now = {s["entity_id"]: s["state"] for s in _states()} if clean["entities"] else {}
        text = f"Виконано {clean['service']}." + (" Стан зараз: " + ", ".join(f"{e} = {now.get(e, '?')}" for e in clean["entities"]) if now else "")
        facade.journal.add(actor, "ha.call", True, text)
        return text
    kind, cid = args["kind"], args["id"]
    _object_guard(facade, kind, cid)             # ще раз: власник міг закрити це, поки запит чекав
    old = _config(kind, cid)
    if _hash(old) != args["base"]:
        _no("Поки запит чекав, текст змінили. Прочитайте його знову й повторіть зміну.")
    if tool == "ha_config_delete":
        ver = _signed(facade, kind, cid, actor, old, None, lambda: remove(kind, cid, old))
        text = f"Видалено: {KINDS[kind]} «{_title(old)}». Копія — версія {ver}."
        facade.journal.add(actor, "ha.config.delete", True, text, {"kind": kind, "id": cid})
        return text
    cfg = args["config"]
    _check_config(facade, kind, cfg, old)        # межі й перевірка ще раз: за цей час могли змінитись і вони
    off = False
    if old is not None:
        off = any(s["state"] == "off" and str((s.get("attributes") or {}).get("id") or "") == cid for s in _states())
    try:
        eid = _signed(facade, kind, cid, actor, old, cfg, lambda: put(kind, cid, cfg, old, wait))
    except Unsure as e:
        facade.journal.add(actor, "ha.config.save", False, f"{KINDS[kind]} «{_title(cfg)}»: {e}", {"kind": kind, "id": cid})
        raise
    except NotLoaded:
        facade.journal.add(actor, "ha.config.save", False, f"{KINDS[kind]} «{_title(cfg)}» не завантажилась; попередній стан повернуто", {"kind": kind, "id": cid})
        raise
    idle = _entity_of(kind, cid)[1]             # вимкнена в реєстрі: Home Assistant її не завантажує зовсім
    text = f"Збережено{'' if idle else ' й завантажено'}: {KINDS[kind]} «{_title(cfg)}» ({eid}, id {cid})." + (" У Home Assistant її вимкнено, тож вона не працює." if idle else " Вона вимкнена, як і була." if off else "")
    facade.journal.add(actor, "ha.config.save", True, text, {"kind": kind, "id": cid})
    return text

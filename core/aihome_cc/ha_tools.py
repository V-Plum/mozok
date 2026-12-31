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

from . import paths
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


def _registry() -> dict:
    global _REG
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
                               "manufacturer": d.get("manufacturer") or "", "unique_id": e.get("unique_id"), "reg_id": e.get("id")}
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
    return {"result": _api("POST", "/api/template", {"template": _s(args, "template", limit=8000)})}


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
            _no("Home Assistant відмовив: токен Mozok не має прав адміністратора.")
        _no(f"Home Assistant відхилив запит (код {e.code}).")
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


def mcp_read(facade, tool: str, args: dict):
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


class Follow:
    """Пройти всередину викликаного: скрипт, сцена, група чи запущена автоматизація можуть відчинити замок, хоча
    назва служби невинна. Небезпечне → HaToolError; чого не видно — теж, крім того, що вже стояло в чинному тексті."""

    def __init__(self, protected: list[str], old=None):
        self.protected, self.seen, self._rows = protected, set(), None
        self.old = set(_ids(old)) if old else set()

    def rows(self) -> dict:
        if self._rows is None:
            self._rows = {s["entity_id"]: s for s in _states()}
        return self._rows

    def _blind(self, eid: str, notes: list[str], why: str) -> None:
        if eid not in self.old:
            _no(f"{eid}: {why}, тож не видно, чи не торкнеться замків або воріт. Це робить людина в Home Assistant.")
        notes.append(f"{eid}: {why}; у тексті це було раніше.")

    def __call__(self, eid: str, notes: list[str], run: bool = False) -> None:
        """run — автоматизацію саме запускають, а не вмикають чи вимикають."""
        eid = eid.strip().lower()
        why = _entity_problem(eid, self.protected)
        if why:
            _no(why)
        if (eid, run) in self.seen:
            return
        self.seen.add((eid, run))
        if len(self.seen) > 60:
            _no("Забагато вкладених викликів.")
        kind = eid.split(".")[0]
        s = self.rows().get(eid)
        members = ((s or {}).get("attributes") or {}).get("entity_id")
        if isinstance(members, (list, tuple)):                                  # група або сцена: усі її сутності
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
                self._blind(eid, notes, "описано в YAML")
            elif "use_blueprint" in cfg:
                self._blind(eid, notes, "дії задає шаблон (blueprint)")
            else:
                try:
                    scan(cfg.get("actions", cfg.get("action", cfg.get("sequence"))), self.protected, notes, frozenset(_services(cfg)), self)
                except HaToolError as e:
                    _no(f"Усередині {eid}: {e}")

    def _member(self, eid: str, member: str, notes: list[str]) -> None:
        try:
            self(member, notes)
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
            if service not in had:
                _no(f"{service}: ця служба агентам недоступна й в автоматизації.")
            notes.append(f"{service}: була в тексті раніше.")
        target = [node.get("target"), node.get("entity_id"), (node.get("data") or {}).get("entity_id") if isinstance(node.get("data"), dict) else node.get("data")]
        domain = service.split(".")[0]
        for eid in _ids(target):
            follow(eid, notes, run=service == "automation.trigger")
        if domain == "script" and service not in ("script.turn_on", "script.turn_off", "script.toggle", "script.reload"):
            follow(service, notes)
        if domain == "scene":
            _loose(node.get("data"), protected)
        blind = re.search(r"\{[{%]", json.dumps(target, ensure_ascii=False)) or (isinstance(node.get("target"), dict) and set(node["target"]) - {"entity_id"})
        if blind and service in ("script.turn_on", "script.toggle", "scene.turn_on", "automation.trigger"):
            _no(f"{service}: ціль має бути названа поіменно, інакше не видно, що запуститься.")
        t = node.get("target")
        if isinstance(t, dict) and any(t.get(k) for k in ("area_id", "floor_id", "label_id", "device_id")):
            if service.split(".")[0] == "homeassistant":
                _no(f"{service} для цілої зони чи пристрою зачепить і замки з воротами. Назвіть сутності або службу домену (light.turn_off).")
            notes.append(f"{service} діє на всю зону, мітку чи пристрій.")
        if re.search(r"\{[{%]", json.dumps(target, ensure_ascii=False)):
            if service.split(".")[0] == "homeassistant":
                _no(f"{service} із ціллю-шаблоном не дозволено: не видно, чого торкнеться. Візьміть службу домену.")
            notes.append(f"{service}: ціль обчислює шаблон.")
        if domain in ("button", "input_button"):
            notes.append(f"{service}: що саме робить кнопка, з назви не видно.")
    elif service is not None:
        _no("Поле action має бути рядком на кшталт light.turn_on.")
    if "scene" in node and isinstance(node["scene"], str):
        follow(node["scene"], notes)
    if "device_id" in node and "domain" in node:                              # дія пристрою з редактора
        if node["domain"] in FORBIDDEN:
            _no(f"Дія пристрою домену {node['domain']}: агентам недоступна. Це робить людина в Home Assistant.")
        ref = str(node.get("entity_id") or "")
        if ref:                                                               # редактор пише не id сутності, а її номер у реєстрі
            eid = ref if "." in ref else next((e for e, r in _registry().items() if r.get("reg_id") == ref), None)
            if eid:
                follow(eid, notes)
            else:
                notes.append("Дія пристрою посилається на невідому сутність.")
        if node["domain"] in ("mqtt", "zha", "zwave_js"):
            notes.append(f"Дія пристрою через {node['domain']}.")
    for k, v in node.items():
        if k not in _NOT_ACTIONS and k not in ("data", "target", "variables", "metadata", "event_data"):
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
        for eid in cfg["entities"]:
            why = _entity_problem(str(eid).lower(), prot)
            if why:
                _no(why)
        return notes
    if not str(cfg.get("alias") or "").strip():
        _no("Потрібна назва: поле alias.")
    if "use_blueprint" in cfg:
        for eid in _ids(cfg["use_blueprint"]):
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
    where = _bad_time(cfg)
    if where:
        _no(f"{where}: час має бути рядком «11:00:00». Без лапок YAML читає його як число секунд, і автоматизація не завантажиться.")
    scan(actions, prot, notes, frozenset(_services(old or {})), Follow(prot, old))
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
    for eid in ids:
        follow(eid, notes, run=service == "automation.trigger")
    if domain == "script" and service not in ("script.turn_on", "script.turn_off", "script.toggle", "script.reload"):
        if service not in names:
            _no(f"Скрипту {service} немає. Перелік — ha_configs.")
        follow(service, notes)                                                # script.назва — і служба, і сутність
    if domain == "scene":
        _loose(data, prot)
    if domain in ("button", "input_button"):
        notes.append("Що саме робить кнопка, з назви не видно.")
    note = "".join(f"⚠ {n}\n" for n in dict.fromkeys(notes))
    summary = note + service + (("\n" + "\n".join(f"{names[e]} ({e})" for e in ids)) if ids else "") + ("\n\n" + _dump(data) if data else "")
    return {"service": service, "entities": ids, "data": data}, "confirm", "Виконати в Home Assistant", ", ".join(names[e] for e in ids[:4]) or service, summary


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


def _loaded(kind: str, cid: str, wait: float, sleep=time.sleep) -> str | None:
    """Стан після запису: id сутності, якщо завантажилась; інакше None."""
    end = time.time() + wait
    while True:
        for s in _states():
            if s["entity_id"].startswith(kind + ".") and s["state"] != "unavailable":
                if str((s.get("attributes") or {}).get("id") or "") == cid or (kind == "script" and s["entity_id"] == f"script.{cid}"):
                    return s["entity_id"]
        if time.time() >= end:
            return None
        sleep(1)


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
    path = f"/api/config/{kind}/config/{urllib.parse.quote(cid, safe='')}"
    old = _config(kind, cid)
    if _hash(old) != args["base"]:
        _no("Поки запит чекав, текст змінили. Прочитайте його знову й повторіть зміну.")
    if tool == "ha_config_delete":
        ver = _save_backup(kind, cid, old)
        _api("DELETE", path)
        text = f"Видалено: {KINDS[kind]} «{_title(old)}». Копія — версія {ver}."
        facade.journal.add(actor, "ha.config.delete", True, text, {"kind": kind, "id": cid})
        return text
    cfg = args["config"]
    _check_config(facade, kind, cfg, old)        # межі й перевірка ще раз: за цей час могли змінитись і вони
    off = False
    if old is not None:
        _save_backup(kind, cid, old)
        off = any(s["state"] == "off" and str((s.get("attributes") or {}).get("id") or "") == cid for s in _states())
    _api("POST", path, cfg)
    eid = _loaded(kind, cid, wait)
    if eid is None:
        if old is not None:
            _api("POST", path, {k: v for k, v in old.items() if k != "id"})
        else:
            _api("DELETE", path)
        facade.journal.add(actor, "ha.config.save", False, f"{KINDS[kind]} «{_title(cfg)}» не завантажилась; попередній стан повернуто", {"kind": kind, "id": cid})
        _no("Home Assistant записав текст, але не завантажив його. Попередній стан повернуто. Причина — у ha_log.")
    text = f"Збережено й завантажено: {KINDS[kind]} «{_title(cfg)}» ({eid}, id {cid})." + (" Вона вимкнена, як і була." if off else "")
    facade.journal.add(actor, "ha.config.save", True, text, {"kind": kind, "id": cid})
    return text

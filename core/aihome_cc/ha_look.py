"""Читання Home Assistant для агентів (AH-184): стани, історія, служби, тексти автоматизацій, прогони, журнал. Нічого не змінює."""
from __future__ import annotations
import datetime
import json
import urllib.error
import urllib.parse

from . import eyes
from .ha_base import HaToolError, _cid, _entity, _kind, _n, _name, _no, _s
from .ha_limits import _service_problem


def _read_states(args: dict) -> dict:
    words = _s(args, "search", True).lower().split()
    domain, area, state = _s(args, "domain", True).lower(), _s(args, "area", True).lower(), _s(args, "state", True).lower()
    limit = int(_n(args, "limit", 60, 1, 300))
    rows, reg = ht._states(), ht._registry()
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
    s = next((s for s in ht._states() if s["entity_id"] == eid), None)
    r = ht._registry().get(eid) or {}
    if s is None:
        if r:
            _no(f"Сутність {eid} є в реєстрі, але стану не має: її вимкнено або інтеграція не завантажилась.")
        _no(f"Сутності {eid} немає. Пошук — ha_states.")
    rel = (ht._ws({"type": "search/related", "item_type": "entity", "item_id": eid}) or [None])[0] or {}
    attrs = {k: v for k, v in (s.get("attributes") or {}).items() if k not in ("access_token", "entity_picture")}
    return {"id": eid, "state": s["state"], "attributes": attrs, "changed": s.get("last_changed"), "updated": s.get("last_updated"),
            **{k: r.get(k) or "" for k in ("area", "device", "model", "manufacturer", "platform")},
            "used_in": {k: rel[k] for k in ("automation", "script", "scene", "group") if rel.get(k)}}


def _read_history(args: dict) -> dict:
    eid, hours = _entity(_s(args, "entity")), _n(args, "hours", 24, 0.1, 240)
    start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
    q = urllib.parse.urlencode({"filter_entity_id": eid, "minimal_response": "", "no_attributes": "",
                                "end_time": datetime.datetime.now(datetime.timezone.utc).isoformat()})
    rows = ht._api("GET", f"/api/history/period/{urllib.parse.quote(start.isoformat())}?{q}", timeout=60)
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
    return {"result": eyes.hide_keys(ht._api("POST", "/api/template", {"template": _s(args, "template", limit=8000)}))}


def _read_services(args: dict) -> dict:
    d = _s(args, "domain").lower()
    row = next((x for x in ht._api("GET", "/api/services") or [] if x["domain"] == d), None)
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
    reg, out = ht._registry(), []
    for s in ht._states():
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


def _read_config(args: dict) -> dict:
    kind, cid, ver = _kind(args), _cid(args), _s(args, "version", True)
    have = ht._backups(kind, cid)
    if ver:
        if ver not in have:
            _no("Такої збереженої версії немає. Перелік — у backups.")
        return {"kind": kind, "id": cid, "version": ver, "config": json.loads((ht._backup_dir(kind, cid) / f"{ver}.json").read_text(encoding="utf-8"))}
    c = ht._config(kind, cid)
    if c is None:
        _no("Такого id немає або це описано в YAML і через Mozok не редагується. Перелік — ha_configs." +
            (f" Збережені версії видаленого: {', '.join(have[:5])}." if have else ""))
    return {"kind": kind, "id": cid, "config": c, "backups": have}


def _read_trace(args: dict) -> dict:
    kind, cid, run = _kind(args), _cid(args), _s(args, "run_id", True)
    if kind == "scene":
        _no("У сцен прогонів немає.")
    if run:
        t = ht._ws({"type": "trace/get", "domain": kind, "item_id": cid, "run_id": run})[0]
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
    rows = ht._ws({"type": "trace/list", "domain": kind, "item_id": cid})[0]
    if rows is None:
        _no("Home Assistant не віддав прогони: токен Mozok має належати адміністраторові.")
    return {"runs": [{"run_id": r["run_id"], "start": (r.get("timestamp") or {}).get("start"), "trigger": r.get("trigger"), "execution": r.get("script_execution"),
                      "last_step": r.get("last_step"), "error": r.get("error")} for r in rows][::-1]}


def _read_log(args: dict) -> dict:
    words, limit = _s(args, "search", True).lower().split(), int(_n(args, "limit", 30, 1, 100))
    rows = ht._ws({"type": "system_log/list"})[0]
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
    clean, _risk, title, target, summary = ht.mcp_plan(facade, "ha_config_save", args)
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


# Наприкінці, бо ha_tools сам імпортує цей модуль; потрібне лише під час викликів. Імпортувати цей модуль — через ha_tools.
from . import ha_tools as ht  # noqa: E402

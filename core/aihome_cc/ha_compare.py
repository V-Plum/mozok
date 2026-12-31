"""Порівняння «до» й «після» прогону: знімок стану дому, різниця і її стислий вигляд."""
from __future__ import annotations

from .ha_groups import narrow


def snapshot(ha, live: bool = False) -> dict:
    """live=True — ще й те, що потрібне стеженню після прогону (у файл знімка не йде): чи HA вже повністю запустився
    і які сутності справді є й відповідають."""
    states = ha.get("/api/states", 60)
    cfg = ha.get("/api/config")
    snap = {"version": cfg["version"], "states": len(states),
            "unavailable": sorted(s["entity_id"] for s in states if s["state"] in ("unavailable", "unknown")),
            "automations": {s["entity_id"]: s["state"] for s in states if s["entity_id"].startswith("automation.")},
            "entries": {e["entry_id"]: {"name": f'{e["domain"]}: {e["title"]}', "state": e["state"]}
                        for e in ha.get("/api/config/config_entries/entry", 60)},
            "os": None, "addons": {}}
    try:
        snap["os"] = ha.sup("/os/info").get("version")
        snap["addons"] = {a["slug"]: {"name": a["name"], "state": a["state"], "version": a["version"]}
                          for a in ha.sup("/addons").get("addons", [])}
    except Exception:                    # noqa: BLE001 — без Supervisor (Container/Core) знімок усе одно корисний
        pass
    if live:
        snap["running"] = cfg.get("state") == "RUNNING"
        snap["good"] = [s["entity_id"] for s in states if s["state"] not in ("unavailable", "unknown")]
    return snap


def diff(a: dict, b: dict) -> dict:
    """Що змінилось між знімками. `worse` — те, на що людині варто глянути."""
    out = {"version": [a["version"], b["version"]], "os": [a.get("os"), b.get("os")], "states": [a["states"], b["states"]],
           "newly_unavailable": sorted(set(b["unavailable"]) - set(a["unavailable"])),
           "came_back": len(set(a["unavailable"]) - set(b["unavailable"])),
           "entries": [], "automations": [], "addons": []}
    for k, e in a["entries"].items():
        now = (b["entries"].get(k) or {}).get("state", "немає")
        if now != e["state"] and e["state"] == "loaded":
            out["entries"].append({"id": k, "name": e["name"], "was": e["state"], "now": now})
    for k, was in a["automations"].items():
        now = b["automations"].get(k, "немає")
        if now != was and was == "on":
            out["automations"].append({"name": k, "was": was, "now": now})
    for k, x in a["addons"].items():
        y = b["addons"].get(k) or {}
        if x["state"] == "started" and y.get("state") != "started":
            out["addons"].append({"id": k, "name": x["name"], "was": x["state"], "now": y.get("state", "немає")})
    out["addon_versions"] = [{"name": x["name"], "was": x["version"], "now": b["addons"][k]["version"]}
                             for k, x in a["addons"].items() if k in b["addons"] and b["addons"][k]["version"] != x["version"]]
    out["worse"] = len(out["newly_unavailable"]) + len(out["entries"]) + len(out["automations"]) + len(out["addons"])
    return out


def shrink(rep: dict, now: dict) -> dict:
    """Звіт прогону проти теперішнього знімка: що з «гіршого» вже повернулось, зі звіту зникає. Лише зменшує —
    нове лихо, яке сталось пізніше, до цього прогону не дописується."""
    down = set(now.get("unavailable") or [])
    good = set(now["good"]) if now.get("good") is not None else None
    entries, addons = now.get("entries") or {}, now.get("addons") or {}
    autos = now.get("automations") or {}
    def fine(row, book, want):           # за id; рядок старого звіту без id — за назвою, лише якщо така назва одна
        if row.get("id") is not None:
            return (book.get(row["id"]) or {}).get("state") == want
        same = [v for v in book.values() if v.get("name") == row["name"]]
        return len(same) == 1 and same[0].get("state") == want
    out = dict(rep,
               # «повернулась» — це є й відповідає; сутність, якої в HA зараз просто немає (ще не завантажилась,
               # вимкнена чи видалена), зі звіту не зникає
               newly_unavailable=[e for e in rep.get("newly_unavailable") or [] if (e not in good if good is not None else e in down)],
               entries=[x for x in rep.get("entries") or [] if not fine(x, entries, "loaded")],
               automations=[x for x in rep.get("automations") or [] if autos.get(x["name"]) != "on"],
               addons=[x for x in rep.get("addons") or [] if not fine(x, addons, "started")])
    if rep.get("groups"):
        out["groups"] = narrow(rep["groups"], out["newly_unavailable"])
    out["worse"] = len(out["newly_unavailable"]) + len(out["entries"]) + len(out["automations"]) + len(out["addons"])
    out["recovered"] = int(rep.get("recovered") or 0) + int(rep.get("worse") or 0) - out["worse"]
    return out

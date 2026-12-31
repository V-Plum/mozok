"""Скільки разів спрацювала б автоматизація за останні дні (AH-233): тригери чернетки проганяються по історії станів.

Лише читання й лише те, що можна порахувати чесно: зміна стану, поріг числа, час. Решта тригерів (шаблон, подія, вебхук…)
перелічується як «не пораховано». Умови до уваги не беруться — це сказано там, де число показують.
"""
from __future__ import annotations
import datetime
import urllib.parse

DAYS = 3
MAX_ENTITIES = 10
MAX_LAST = 5
_DEAD = ("unavailable", "unknown")


def _list(v) -> list:
    return v if isinstance(v, list) else [] if v is None else [v]


def _secs(v) -> float | None:
    """`for`: «00:02:00», число секунд або {minutes: 2}. Шаблон — None."""
    try:
        if isinstance(v, dict):
            unit = {"days": 86400, "hours": 3600, "minutes": 60, "seconds": 1, "milliseconds": 0.001}
            return float(sum(float(x) * unit[k] for k, x in v.items()))
        if isinstance(v, str) and ":" in v:
            p = [float(x) for x in v.split(":")]
            return p[0] * 3600 + p[1] * 60 + (p[2] if len(p) > 2 else 0)
        return float(v or 0)
    except (KeyError, TypeError, ValueError):
        return None


def _ts(text) -> float:
    return datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _state_hits(tr: dict, rows: list[tuple[float, str]], now: float) -> list[float] | None:
    if tr.get("attribute") is not None:
        return None
    hold = _secs(tr.get("for"))
    if hold is None:
        return None
    if not any(k in tr for k in ("to", "from", "not_to", "not_from")):
        return None                                  # без жодного з них Home Assistant реагує й на зміну атрибутів, а їх в історії немає
    to, frm, nto, nfrm = ([str(x) for x in _list(tr.get(k))] for k in ("to", "from", "not_to", "not_from"))
    out = []
    for i in range(1, len(rows)):
        (_, was), (t, st) = rows[i - 1], rows[i]
        if was == st or (to and st not in to) or (frm and was not in frm) or (nto and st in nto) or (nfrm and was in nfrm):
            continue
        end = rows[i + 1][0] if i + 1 < len(rows) else now
        if hold and end - t < hold:
            continue
        out.append(t + hold)
    return out


def _numeric_hits(tr: dict, rows: list[tuple[float, str]], now: float) -> list[float] | None:
    above, below, hold = tr.get("above"), tr.get("below"), _secs(tr.get("for"))
    if tr.get("attribute") is not None or tr.get("value_template") or hold is None or any(x is not None and _num(x) is None for x in (above, below)):
        return None                                  # поріг — інша сутність чи шаблон
    lo, hi = _num(above), _num(below)

    def inside(v) -> bool:
        n = _num(v)
        return n is not None and (lo is None or n > lo) and (hi is None or n < hi)
    out, since = [], None
    for i, (t, st) in enumerate(rows):
        if not inside(st):
            since = None
            continue
        if since is None and i:
            since = t
            end = next((u for u, s in rows[i + 1:] if not inside(s)), now)
            if not hold or end - t >= hold:
                out.append(t + hold)
        elif since is None:
            since = t                                # на початку вікна вже було в межах: це не перетин
    return out


def _time_hits(tr: dict, start: float, now: float) -> list[float] | None:
    days = [str(x) for x in _list(tr.get("weekday"))]
    out = []
    for at in _list(tr.get("at")):
        s = _secs(at) if isinstance(at, str) and at.replace(":", "").isdigit() else None
        if s is None:
            return None
        d = datetime.datetime.fromtimestamp(start).replace(hour=0, minute=0, second=0, microsecond=0)
        while d.timestamp() <= now:
            when = d.replace(hour=int(s // 3600) % 24, minute=int(s % 3600 // 60), second=int(s % 60)).timestamp()
            if start <= when <= now and (not days or ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[d.weekday()] in days):
                out.append(when)
            d += datetime.timedelta(days=1)
    return out


def _from(rows: list, start: float) -> list:
    """Історія від `start`: стан, що діяв тоді, і все пізніше."""
    k = max(i for i, (t, _) in enumerate(rows) if t <= start)
    return [(start, rows[k][1]), *rows[k + 1:]]


def replay(api, triggers, now: float, days: float = DAYS) -> dict:
    """`api(method, path, timeout=)` — читання з Home Assistant. {days, times, last: [час…], skipped: [вид…]}."""
    start, hits, skipped, seen = now - days * 86400, [], [], {}
    flat = []
    for t in _list(triggers):
        flat += _list(t.get("triggers")) if isinstance(t, dict) and "triggers" in t else [t]
    ids = []
    for t in flat:
        if isinstance(t, dict) and (t.get("trigger") or t.get("platform")) in ("state", "numeric_state"):
            ids += [e.strip() for x in _list(t.get("entity_id")) for e in str(x).split(",") if e.strip()]
    ids = list(dict.fromkeys(ids))
    if ids and len(ids) <= MAX_ENTITIES:
        q = urllib.parse.urlencode({"filter_entity_id": ",".join(ids), "minimal_response": "", "no_attributes": "",
                                    "end_time": datetime.datetime.fromtimestamp(now, datetime.timezone.utc).isoformat()})
        begin = urllib.parse.quote(datetime.datetime.fromtimestamp(start, datetime.timezone.utc).isoformat())
        for rows in api("GET", f"/api/history/period/{begin}?{q}", timeout=30) or []:
            if rows:
                seen[rows[0].get("entity_id")] = [(_ts(x.get("last_changed") or x.get("last_updated")), str(x.get("state"))) for x in rows]
    firsts = [rows[0][0] for rows in seen.values() if rows]
    if firsts and max(firsts) > start + 3600:         # історія коротша за вікно: рахуємо й називаємо лише те, що є
        start = max(firsts)
        days = max(1, round((now - start) / 3600)) / 24
        seen = {e: rows if rows[0][0] >= start else _from(rows, start) for e, rows in seen.items() if rows}
        days = round(days) if days >= 2 else days
    for t in flat:
        if not isinstance(t, dict):
            continue
        kind = str(t.get("trigger") or t.get("platform") or "?")
        if t.get("enabled") is False:
            continue
        if kind == "time":
            got = _time_hits(t, start, now)
        elif kind in ("state", "numeric_state"):
            mine = [e.strip() for x in _list(t.get("entity_id")) for e in str(x).split(",") if e.strip()]
            fn = _state_hits if kind == "state" else _numeric_hits
            parts = [fn(t, seen[e], now) if e in seen else None for e in mine]      # немає історії — не «нуль разів», а «не пораховано»
            got = None if not parts or any(p is None for p in parts) else [x for p in parts for x in p]
        else:
            got = None
        if got is None:
            skipped.append(kind)
        else:
            hits += got
    hits.sort()
    return {"days": days, "times": len(hits), "last": hits[-MAX_LAST:], "skipped": sorted(set(skipped)), "counted": len(skipped) < len([t for t in flat if isinstance(t, dict) and t.get("enabled") is not False])}

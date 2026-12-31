"""Описові перевірки плагінів: сутності Home Assistant, порт, вебадреса (AH-159). Опис полів — docs/PLUGINS.md."""
from __future__ import annotations

import datetime
import fnmatch
import math
import socket
import time
import urllib.error
import urllib.request

from .plugin_words import remember, say

MEMORY = "plugin_over."         # ключ пам'яті вартового: відколи число за межею
EMPTY = "plugin_empty."            # ключ пам'яті: минулого разу жодної сутності не знайшлося
GAP = 3 * 3600.0                   # с без показів (або без самої сутності), після яких відлік забуто; найрідший вартовий ходить щогодини


def _num(v):
    try:
        n = float(v)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def _match(c: dict, s: dict) -> bool:
    eid, attrs = s["entity_id"], s.get("attributes") or {}
    pats = c.get("entity") or c.get("entities") or "*"
    pats = [pats] if isinstance(pats, str) else pats
    if not any(fnmatch.fnmatchcase(eid, p) for p in pats) or eid in (c.get("except") or []):
        return False
    kinds = c.get("device_class") or []          # один клас, перелік або рядок через кому (так його дає налаштування)
    kinds = [x.strip() for x in kinds.split(",")] if isinstance(kinds, str) else kinds
    return not kinds or attrs.get("device_class") in kinds


def _began(s: dict, now: float) -> float:
    try:
        return min(now, datetime.datetime.fromisoformat(s["last_changed"]).timestamp())
    except (KeyError, TypeError, ValueError):
        return now


def _slots(s: dict) -> dict:
    a = s.get("attributes") or {}
    unit = a.get("unit_of_measurement")
    return {"name": a.get("friendly_name") or s["entity_id"], "state": s["state"], "unit": f" {unit}" if unit else "", "entity": s["entity_id"]}


def _whole(v) -> bool:
    return (isinstance(v, dict) and {"limits", "en", "told"} <= v.keys() and isinstance(v.get("text"), str)
            and all(isinstance(v.get(k), (int, float)) for k in ("since", "seen")) and isinstance(v.get("gone", 0), (int, float)))


def _recall(rec, now: float, known: set[str] | None) -> dict:
    """Що пам'ятаємо з минулого проходу; пошкоджене чи записане іншою версією — ніби не було.
    Про що сказано, вирішує вартовий (known; None — не він питає): знята з паузою проблема починається заново. Перевірка
    довго не йшла (комп'ютер вимкнено, Home Assistant лежав): лишається лише те, що він досі тримає відкритим."""
    if not isinstance(rec, dict) or not isinstance(rec.get("at"), (int, float)) or not isinstance(rec.get("over"), dict):
        return {}
    long, out = now - rec["at"] > GAP, {}
    for k, v in rec["over"].items():
        if _whole(v) and (k in (known or ()) or not long and not (v["told"] and known is not None)):
            out[k] = {x: y for x, y in v.items() if x != "gone" or not long}      # поки перевірка не йшла, відсутність не рахується
    return out


def entity_problems(cid: str, c: dict, states: list[dict], now: float, memory: dict | None = None) -> list[tuple[str, str]]:
    """Сутності, що порушують умову. Кілька умов — досить однієї.

    Число за межею: last_changed оновлюється з кожним новим показом, тож відлік `minutes` ведемо самі, у memory — від
    першого показу за межею. Датчик замовк або зник, коли про проблему вже сказано, — вона триває: одужання не було.
    Сутності немає в переліку довше за GAP — її прибрали. Перерва в показах понад GAP чи інша межа починають відлік
    заново, якщо про проблему ще не казали."""
    out, wait, limits = [], float(c.get("minutes") or 0) * 60, [c.get("below"), c.get("above")]
    opened = (memory or {}).get("known")                        # проблеми, про які вартовий уже сказав
    known = None if opened is None else {k[len(cid) + 1:] for k in opened if k.startswith(cid + ":")}
    was, keep = _recall((memory or {}).get(MEMORY + cid), now, known), {}
    for k in was.values():
        remember(k["text"], k["en"])        # після перезапуску: «знову гаразд» теж має бути мовою людини
    numeric = limits != [None, None]
    seen = [s for s in states if _match(c, s)]
    for s in seen:
        eid, v, n = s["entity_id"], s["state"], _num(s["state"])
        over = ((c.get("below") is not None and n is not None and n < float(c["below"]))
                or (c.get("above") is not None and n is not None and n > float(c["above"])))
        named = ((c.get("state") is not None and v in _strs(c["state"]))
                 or (c.get("not_state") is not None and v not in _strs(c["not_state"])))
        old = was.pop(eid, None)
        if over:
            go_on = old and (old["told"] or (now - old["seen"] <= GAP and old["limits"] == limits))
            text, english = say(c, _slots(s), "{name}: {state}{unit}")
            keep[eid] = {"since": old["since"] if go_on else _began(s, now), "seen": now, "limits": limits, "text": text, "en": english}
            keep[eid]["told"] = eid in (known or ()) or now - keep[eid]["since"] >= wait
            continue
        if numeric and n is None and old:                       # unavailable, unknown
            old.pop("gone", None)
            keep[eid] = old
        if named and not (eid in keep and keep[eid]["told"]) and now - _began(s, now) >= wait:
            out.append((f"{cid}:{eid}", say(c, _slots(s), "{name}: {state}{unit}")[0]))
    for eid, old in was.items():                                # у переліку немає: Home Assistant ще завантажується або сутність прибрали
        if now - old.setdefault("gone", now) <= GAP:            # рахуємо від першого проходу без неї: до того ядро могло не працювати
            keep[eid] = old
    for eid, k in keep.items():
        if k["told"]:
            remember(k["text"], k["en"])
            out.append((f"{cid}:{eid}", k["text"]))
    if numeric and memory is not None:
        memory[MEMORY + cid] = {"at": now, "over": keep}
    if c.get("must_exist"):
        before = memory is None or memory.get(EMPTY + cid)
        if memory is not None:
            memory[EMPTY + cid] = not seen
        if not seen and (before or "missing" in (known or ())):      # раз — Home Assistant ще завантажується; вдруге поспіль — справді немає
            out.append((f"{cid}:missing", f"Сутностей для перевірки «{c['title']}» немає в Home Assistant"))
    return out


def _strs(v) -> list[str]:
    conv = {True: "on", False: "off"}            # YAML читає on/off без лапок як логічні значення
    return [conv.get(x, str(x)) if isinstance(x, bool) else str(x) for x in (v if isinstance(v, list) else [v])]


def http_problem(cid: str, c: dict) -> list[tuple[str, str]]:
    want, why = int(c.get("expect", 200)), ""
    for _ in range(2):
        try:
            with urllib.request.urlopen(c["http"], timeout=float(c.get("timeout", 8))) as r:
                got = r.status
        except urllib.error.HTTPError as e:
            got = e.code
        except Exception:                # noqa: BLE001
            got, why = None, "не відповідає"
        if got == want:
            return []
        why = why if got is None else f"відповів кодом {got}"
        time.sleep(1)
    return [(f"{cid}:http", say(c, {}, f"{c['title']}: {why}")[0])]


def tcp_problem(cid: str, c: dict) -> list[tuple[str, str]]:
    host, _, port = str(c["tcp"]).rpartition(":")
    for _ in range(2):
        try:
            socket.create_connection((host, int(port)), timeout=float(c.get("timeout", 5))).close()
            return []
        except (OSError, ValueError):            # ValueError — адреса чи порт, яких не буває
            time.sleep(1)
    return [(f"{cid}:tcp", say(c, {}, f"{c['title']}: не відповідає")[0])]

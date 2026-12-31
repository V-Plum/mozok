"""Описові перевірки плагінів: сутності Home Assistant, порт, вебадреса (AH-159). Опис полів — docs/PLUGINS.md."""
from __future__ import annotations

import datetime
import fnmatch
import math
import socket
import time
import urllib.error
import urllib.request

MEMORY = "plugin_over."         # ключ пам'яті вартового: відколи число за межею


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


def _text(c: dict, s: dict) -> str:
    a = s.get("attributes") or {}
    text = str(c.get("message") or "{name}: {state}{unit}")
    for k, x in (("name", a.get("friendly_name") or s["entity_id"]), ("state", s["state"]),
                 ("unit", (" " + a["unit_of_measurement"]) if a.get("unit_of_measurement") else ""), ("entity", s["entity_id"])):
        text = text.replace("{" + k + "}", str(x))
    return text


def entity_problems(cid: str, c: dict, states: list[dict], now: float, memory: dict | None = None) -> list[tuple[str, str]]:
    """Сутності, що порушують умову. Кілька умов — досить однієї.

    Число за межею: last_changed оновлюється з кожним новим показом, тож відлік `minutes` ведемо самі, у memory — від
    першого показу за межею. Датчик замовк, коли проблема вже була, — вона триває: про одужання ніхто не повідомляв."""
    out, wait = [], float(c.get("minutes") or 0) * 60
    was = (memory or {}).get(MEMORY + cid)
    was, keep = was if isinstance(was, dict) else {}, {}
    numeric = c.get("below") is not None or c.get("above") is not None
    seen = [s for s in states if _match(c, s)]
    for s in seen:
        eid, v, n = s["entity_id"], s["state"], _num(s["state"])
        over = ((c.get("below") is not None and n is not None and n < float(c["below"]))
                or (c.get("above") is not None and n is not None and n > float(c["above"])))
        named = ((c.get("state") is not None and v in _strs(c["state"]))
                 or (c.get("not_state") is not None and v not in _strs(c["not_state"])))
        old = was.get(eid) if isinstance(was.get(eid), dict) else None
        text = _text(c, s)
        if over:
            since = old["since"] if old else _began(s, now)
            keep[eid] = {"since": since, "text": text}
        elif numeric and n is None and old and not named:       # unavailable, unknown
            since, text, over = old["since"], old["text"], True
            keep[eid] = old
        if (over and now - since >= wait) or (named and now - _began(s, now) >= wait):
            out.append((f"{cid}:{eid}", text))
    if numeric and memory is not None:
        memory[MEMORY + cid] = keep
    if c.get("must_exist") and not seen:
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
    return [(f"{cid}:http", str(c.get("message") or f"{c['title']}: {why}"))]


def tcp_problem(cid: str, c: dict) -> list[tuple[str, str]]:
    host, _, port = str(c["tcp"]).rpartition(":")
    for _ in range(2):
        try:
            socket.create_connection((host, int(port)), timeout=float(c.get("timeout", 5))).close()
            return []
        except (OSError, ValueError):            # ValueError — адреса чи порт, яких не буває
            time.sleep(1)
    return [(f"{cid}:tcp", str(c.get("message") or f"{c['title']}: не відповідає"))]

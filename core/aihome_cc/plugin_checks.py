"""Описові перевірки плагінів: сутності Home Assistant, порт, вебадреса (AH-159). Опис полів — docs/PLUGINS.md."""
from __future__ import annotations

import fnmatch
import socket
import time
import urllib.error
import urllib.request


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _match(c: dict, s: dict) -> bool:
    eid, attrs = s["entity_id"], s.get("attributes") or {}
    pats = c.get("entity") or c.get("entities") or "*"
    pats = [pats] if isinstance(pats, str) else pats
    if not any(fnmatch.fnmatchcase(eid, p) for p in pats) or eid in (c.get("except") or []):
        return False
    return not c.get("device_class") or attrs.get("device_class") == c["device_class"]


def entity_problems(cid: str, c: dict, states: list[dict], now: float) -> list[tuple[str, str]]:
    """Сутності, що порушують умову. Кілька умов — досить однієї."""
    import datetime
    out = []
    for s in states:
        if not _match(c, s):
            continue
        v, n = s["state"], _num(s["state"])
        bad = ((c.get("below") is not None and n is not None and n < float(c["below"]))
               or (c.get("above") is not None and n is not None and n > float(c["above"]))
               or (c.get("state") is not None and v in _strs(c["state"]))
               or (c.get("not_state") is not None and v not in _strs(c["not_state"])))
        if bad and c.get("minutes"):
            try:
                since = datetime.datetime.fromisoformat(s["last_changed"]).timestamp()
                bad = now - since >= float(c["minutes"]) * 60
            except (KeyError, ValueError):
                pass
        if bad:
            a = s.get("attributes") or {}
            text = str(c.get("message") or "{name}: {state}{unit}")
            for k, x in (("name", a.get("friendly_name") or s["entity_id"]), ("state", v),
                         ("unit", (" " + a["unit_of_measurement"]) if a.get("unit_of_measurement") else ""), ("entity", s["entity_id"])):
                text = text.replace("{" + k + "}", str(x))
            out.append((f"{cid}:{s['entity_id']}", text))
    if not out and c.get("must_exist") and not any(_match(c, s) for s in states):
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
        except OSError:
            time.sleep(1)
    return [(f"{cid}:tcp", str(c.get("message") or f"{c['title']}: не відповідає"))]

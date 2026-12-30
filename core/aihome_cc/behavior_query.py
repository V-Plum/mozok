"""Behavior Analytics Фаза B — аналітика над стором колектора через DuckDB.

Курований, ПАРАМЕТРИЗОВАНИЙ інтерфейс (НЕ сирий SQL від агента): агент обирає
вимір + фільтри + вікно, а SQL будуємо ми — виміри з whitelist, значення через
параметри (?), ліміти int. Читає `behavior\\store\\events-*.jsonl(.gz)` напряму
(DuckDB), для «останні N год» бере лише файли потрібних днів (за датою в імені).

READ-ONLY. Приватність: дані локальні, назовні лише агреговані лічильники.
"""
from __future__ import annotations
import datetime
import glob
import os

from . import paths

STORE = str(paths.house("behavior", "store"))

# whitelist вимірів → SQL-вираз групування.
# 'hour': read_json_auto виводить ts як TIMESTAMP → substr падає; strftime коректний.
# ts::TIMESTAMP — захисно (працює і якщо тип колись стане VARCHAR). Година в UTC.
_DIM = {
    "role": "role", "zone": "zone", "entity": "eid", "domain": "domain",
    "reason": "reason", "floor": "floor", "src": "src",
    "hour": "strftime(ts::TIMESTAMP, '%H')",
}


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _cutoff(hours):
    if not hours:
        return None
    return (_now() - datetime.timedelta(hours=float(hours))).strftime("%Y-%m-%dT%H:%M:%S")


def _files(hours):
    """Файли стору; для скінченного вікна — лише дні >= дати відсічки (за іменем)."""
    fs = sorted(glob.glob(os.path.join(STORE, "events-*.jsonl"))
                + glob.glob(os.path.join(STORE, "events-*.jsonl.gz")))
    if not fs or not hours:
        return fs
    cut_date = (_now() - datetime.timedelta(hours=float(hours))).strftime("%Y-%m-%d")
    keep = [f for f in fs
            if os.path.basename(f)[7:17] >= cut_date]   # 'events-YYYY-MM-DD…'
    return keep or fs[-1:]


def _src(files):
    lit = "[" + ",".join("'" + f.replace("\\", "/") + "'" for f in files) + "]"
    return (f"read_json_auto({lit}, union_by_name=true, ignore_errors=true, "
            f"format='newline_delimited')")


def _where(hours, zone, role):
    conds, params = [], []
    cut = _cutoff(hours)
    if cut:
        conds.append("ts >= ?"); params.append(cut)
    if zone:
        conds.append("zone = ?"); params.append(str(zone))
    if role:
        conds.append("role = ?"); params.append(str(role))
    return ((" WHERE " + " AND ".join(conds)) if conds else ""), params


def query(dimension="role", hours=24, top=15, zone=None, role=None):
    """Згруповані лічильники за одним виміром. dimension ∈ _DIM."""
    if dimension not in _DIM:
        return {"error": f"dimension має бути один із {sorted(_DIM)}"}
    files = _files(hours)
    if not files:
        return {"error": "стор порожній"}
    try:
        import duckdb
        top = max(1, min(int(top), 200))
        expr = _DIM[dimension]
        src = _src(files)
        where, params = _where(hours, zone, role)
        con = duckdb.connect()
        try:
            total = con.execute(f"SELECT count(*) FROM {src}{where}", params).fetchone()[0]
            rows = con.execute(
                f"SELECT {expr} AS k, count(*) AS n FROM {src}{where} "
                f"GROUP BY k ORDER BY n DESC LIMIT {top}", params).fetchall()
        finally:
            con.close()
        return {"dimension": dimension, "hours": hours, "zone": zone, "role": role,
                "files_scanned": len(files), "total": int(total),
                "top": [{"key": r[0], "count": int(r[1])} for r in rows]}
    except Exception as e:
        return {"error": repr(e)}


def summary(hours=24, top=10):
    """Багатовимірне зведення: за роллю, топ-сутності, за зоною, за reason."""
    files = _files(hours)
    if not files:
        return {"error": "стор порожній"}
    try:
        import duckdb
        top = max(1, min(int(top), 100))
        src = _src(files)
        where, params = _where(hours, None, None)
        con = duckdb.connect()
        try:
            total = con.execute(f"SELECT count(*) FROM {src}{where}", params).fetchone()[0]

            def grp(expr, lim):
                return [{"key": r[0], "count": int(r[1])} for r in con.execute(
                    f"SELECT {expr} AS k, count(*) n FROM {src}{where} GROUP BY k "
                    f"ORDER BY n DESC LIMIT {lim}", params).fetchall()]

            out = {"hours": hours, "files_scanned": len(files), "total": int(total),
                   "by_role": grp("role", 12), "top_entities": grp("eid", top),
                   "by_zone": grp("zone", top), "by_reason": grp("reason", 6)}
        finally:
            con.close()
        return out
    except Exception as e:
        return {"error": repr(e)}

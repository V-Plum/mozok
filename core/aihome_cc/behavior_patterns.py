"""Behavior Analytics Фаза C — патерни й кандидати причинності.

Детермінований, ПОЯСНЮВАНИЙ рушій (НЕ чорна скринька, НЕ LLM): шукає спрямовані
пари подій A→B, що йдуть разом частіше за випадковість, і подає їх як
*кандидатів причинності* — з напрямком, лагом, впевненістю й поясненням «чому
правдоподібно». Рішення (гіпотеза/автоматизація) лишається за агентом+власником.

Метод (lagged conditional probability + lift):
  - Символ події = `eid|new_state` (напр. `light.desk_lamp|on`).
  - Для кожного A рахуємо, скільки його появ мають ≥1 B у вікні W секунд (co).
  - P(B|A) = co / cnt(A);  базова P(B) ≈ cnt(B)*W/span (ймовірність, що випадкове
    W-вікно містить B);  lift = P(B|A) / P(B).  lift≫1 → B тяжіє слідувати за A.
  - median lag — типова затримка; support (co) — на скількох випадках тримається.

Збагачення house-model: zone/floor обох кінців → same-zone / same-floor / cross;
+ прапорець already_automated (обидві сутності разом у чиємусь entities_here).

READ-ONLY. Приватність: назовні лише агреговані кандидати, без «хто саме».
"""
from __future__ import annotations
import datetime
import glob
import os

import yaml

from . import paths

STORE = str(paths.house("behavior", "store"))
AREAS = str(paths.house("house-model", "structure", "areas"))

# Ролі, що несуть ПОВЕДІНКУ (не телеметрію/налаштування). Енергія/environment/
# battery/*_other/device_settings свідомо поза скоупом послідовнісного аналізу.
BEHAVIORAL = ("presence_motion", "lights", "switches", "covers",
              "openings", "locks", "climate", "media")

_META_CACHE: dict | None = None


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


# ---------- house-model: назви сутностей + пари вже-автоматизованих ----------

def _load_meta() -> dict:
    """{eid: {name, zone, role}} + automation-пари (frozenset двох eid → alias).

    Читає area-файли раз, кешує. Кеш скидається лише при рестарті процесу —
    house-model повільнозмінний, це прийнятно.
    """
    global _META_CACHE
    if _META_CACHE is not None:
        return _META_CACHE
    ent: dict[str, dict] = {}
    autopairs: dict[frozenset, str] = {}
    for path in glob.glob(os.path.join(AREAS, "*.yaml")):
        try:
            doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
        except Exception:
            continue
        zone = doc.get("area_id")
        entities = doc.get("entities") or {}
        for role, items in entities.items():
            for it in (items or []):
                eid = it.get("entity_id")
                if eid:
                    ent[eid] = {"name": it.get("name") or eid,
                                "zone": zone, "role": role}
        for auto in (doc.get("automations") or []):
            eids = [e for e in (auto.get("entities_here") or []) if e]
            alias = auto.get("alias") or auto.get("id") or "?"
            for i in range(len(eids)):
                for j in range(i + 1, len(eids)):
                    autopairs.setdefault(frozenset((eids[i], eids[j])), alias)
    _META_CACHE = {"ent": ent, "autopairs": autopairs}
    return _META_CACHE


def _label(sym: str, ent: dict) -> dict:
    """`eid|new` → людино-читна мітка + zone/role з house-model."""
    eid, _, state = sym.partition("|")
    m = ent.get(eid) or {}
    return {"sym": sym, "eid": eid, "state": state,
            "name": m.get("name") or eid,
            "zone": m.get("zone"), "role": m.get("role")}


def _same_device(eid_a: str, eid_b: str) -> bool:
    """Груба евристика: чи дві сутності — з одного пристрою (спільний префікс
    слуга). Redundant-канали (напр. `driveway_exit_car`/`_all_occupancy`)
    корелюють конструктивно, не поведінково → відділяємо їх у звіті."""
    sa = eid_a.split(".", 1)[-1].split("_")
    sb = eid_b.split(".", 1)[-1].split("_")
    shared = 0
    for x, y in zip(sa, sb):
        if x == y:
            shared += 1
        else:
            break
    return shared >= 2 and shared >= min(len(sa), len(sb)) - 2


# ---------- джерело даних (спільне з behavior_query) ----------

def _files(hours):
    fs = sorted(glob.glob(os.path.join(STORE, "events-*.jsonl"))
                + glob.glob(os.path.join(STORE, "events-*.jsonl.gz")))
    if not fs or not hours:
        return fs
    cut_date = (_now() - datetime.timedelta(hours=float(hours))).strftime("%Y-%m-%d")
    keep = [f for f in fs if os.path.basename(f)[7:17] >= cut_date]
    return keep or fs[-1:]


def _src(files):
    lit = "[" + ",".join("'" + f.replace("\\", "/") + "'" for f in files) + "]"
    return (f"read_json_auto({lit}, union_by_name=true, ignore_errors=true, "
            f"format='newline_delimited')")


# ---------- рушій ----------

def sequences(hours=168, window_sec=120, min_support=5, min_lift=2.0,
              top=25, zone=None, role=None, exclude_automated=False):
    """Спрямовані кандидати причинності A→B, ранговані за lift.

    hours        — вікно історії (дефолт 7 днів).
    window_sec   — W: макс. затримка B після A, щоб рахувати як «слідування».
    min_support  — мін. кількість випадків A→B (щоб не ловити шум).
    min_lift     — мін. lift (у скільки разів частіше за випадковість).
    zone/role    — обмежити СТОРОНУ A (тригер) зоною/роллю.
    exclude_automated — прибрати пари, вже покриті наявною автоматизацією.
    """
    files = _files(hours)
    if not files:
        return {"error": "стор порожній"}
    try:
        import duckdb
    except Exception as e:
        return {"error": f"duckdb недоступний: {e!r}"}
    W = max(5, min(int(window_sec), 3600))
    top = max(1, min(int(top), 200))
    min_support = max(1, int(min_support))
    src = _src(files)
    roles = "(" + ",".join("'" + r + "'" for r in BEHAVIORAL) + ")"

    cut = None
    if hours:
        cut = (_now() - datetime.timedelta(hours=float(hours))).strftime(
            "%Y-%m-%dT%H:%M:%S")

    # WHERE для потоку подій. Фільтр zone/role стосується лише сторони A —
    # робимо це нижче на рівні пар, а базовий потік лишаємо повним (B може бути
    # деінде). Тут — спільні фільтри.
    base_conds = [f"reason='change'", f"role IN {roles}",
                  "new IS NOT NULL", "eid IS NOT NULL"]
    if cut:
        base_conds.append(f"ts >= '{cut}'")
    base_where = " AND ".join(base_conds)

    a_conds = []
    if zone:
        a_conds.append(f"a.zone = '{str(zone)}'")
    if role:
        a_conds.append(f"a.role = '{str(role)}'")
    a_filter = (" AND " + " AND ".join(a_conds)) if a_conds else ""

    sql = f"""
    WITH ev AS (
        SELECT ts::TIMESTAMP AS t,
               eid, role, zone, floor,
               eid || '|' || new AS sym
        FROM {src}
        WHERE {base_where}
    ),
    span AS (SELECT epoch(max(t)) - epoch(min(t)) AS sec, count(*) AS n FROM ev),
    cnt AS (SELECT sym, count(*) AS c FROM ev GROUP BY sym),
    a AS (SELECT *, row_number() OVER (ORDER BY t) AS aid FROM ev),
    pairs AS (
        SELECT a.sym AS sa, b.sym AS sb, a.aid AS aid,
               a.zone AS za, a.role AS ra, b.zone AS zb, b.role AS rb,
               a.floor AS fa, b.floor AS fb,
               epoch(b.t) - epoch(a.t) AS lag
        FROM a JOIN ev b
          ON b.t > a.t AND b.t <= a.t + INTERVAL {W} SECOND
         AND a.eid <> b.eid
        WHERE TRUE {a_filter}
    ),
    firstb AS (   -- перша поява кожного B після кожної окремої появи A
        SELECT sa, sb, aid,
               any_value(za) za, any_value(ra) ra, any_value(zb) zb,
               any_value(rb) rb, any_value(fa) fa, any_value(fb) fb,
               min(lag) AS lag
        FROM pairs GROUP BY sa, sb, aid
    ),
    agg AS (
        SELECT sa, sb,
               any_value(za) za, any_value(ra) ra, any_value(zb) zb,
               any_value(rb) rb, any_value(fa) fa, any_value(fb) fb,
               count(*) AS co,
               median(lag) AS med_lag,
               quantile_cont(lag, 0.9) AS p90_lag
        FROM firstb GROUP BY sa, sb
    )
    SELECT agg.*, ca.c AS cnt_a, cb.c AS cnt_b,
           (SELECT sec FROM span) AS span_sec
    FROM agg
    JOIN cnt ca ON ca.sym = agg.sa
    JOIN cnt cb ON cb.sym = agg.sb
    WHERE agg.co >= {min_support}
    """
    con = duckdb.connect()
    try:
        rows = con.execute(sql).fetchall()
        cols = [d[0] for d in con.description]
    except Exception as e:
        con.close()
        return {"error": repr(e)}
    con.close()

    meta = _load_meta()
    ent, autopairs = meta["ent"], meta["autopairs"]
    out = []
    for r in rows:
        d = dict(zip(cols, r))
        span = float(d["span_sec"]) or 1.0
        cnt_a, cnt_b, co = int(d["cnt_a"]), int(d["cnt_b"]), int(d["co"])
        # базова ймовірність, що випадкове W-вікно містить B
        base_b = min(0.99, cnt_b * W / span)
        p_b_given_a = co / cnt_a if cnt_a else 0.0
        lift = (p_b_given_a / base_b) if base_b > 0 else 0.0
        if lift < min_lift:
            continue
        a_lab = _label(d["sa"], ent)
        b_lab = _label(d["sb"], ent)
        za, zb = d["za"] or a_lab["zone"], d["zb"] or b_lab["zone"]
        fa, fb = d["fa"], d["fb"]
        if za and zb and za == zb:
            spatial = "same_zone"
        elif fa and fb and fa == fb:
            spatial = "same_floor"
        else:
            spatial = "cross_floor"
        eid_a, eid_b = a_lab["eid"], b_lab["eid"]
        auto_alias = autopairs.get(frozenset((eid_a, eid_b)))
        if exclude_automated and auto_alias:
            continue
        out.append({
            "a": a_lab, "b": b_lab,
            "support": co, "count_a": cnt_a, "count_b": cnt_b,
            "p_b_given_a": round(p_b_given_a, 3),
            "base_rate_b": round(base_b, 4),
            "lift": round(lift, 1),
            "median_lag_s": round(float(d["med_lag"]), 1),
            "p90_lag_s": round(float(d["p90_lag"]), 1),
            "spatial": spatial,
            "same_device": _same_device(eid_a, eid_b),
            "already_automated": auto_alias,
        })
    # ранжування: сила звʼязку (lift) зважена на підтримку (log support)
    import math
    out.sort(key=lambda x: x["lift"] * math.log(x["support"] + 1), reverse=True)
    out = out[:top]
    return {
        "window_sec": W, "hours": hours, "min_support": min_support,
        "min_lift": min_lift, "zone": zone, "role": role,
        "exclude_automated": exclude_automated,
        "files_scanned": len(files),
        "candidates": out,
        "note": ("Кандидати причинності, НЕ факти. lift = у скільки разів B "
                 "частіше слідує за A, ніж випадково. already_automated!=null → "
                 "патерн уже покрито автоматизацією."),
    }


def _phrase(c: dict) -> str:
    """Одне речення-пояснення кандидата (для людини/агента)."""
    a, b = c["a"], c["b"]
    lag = c["median_lag_s"]
    az = a["zone"] or "?"
    bz = b["zone"] or "?"
    where = (f"у {az}" if c["spatial"] == "same_zone"
             else f"{az} → {bz}")
    return (f"{a['name']} → «{b['state']}» {b['name']} ({where}), "
            f"типово через ~{lag:.0f}с; у {c['p_b_given_a']*100:.0f}% випадків, "
            f"×{c['lift']:.0f} до випадкового; на {c['support']} подіях.")


def report(hours=336, window_sec=180, min_support=8, min_lift=4.0, top=40):
    """Курований звіт кандидатів: розділяє поведінкові ланцюги, вже-автоматизовані
    й сенсорні артефакти. Дефолт — 14 днів, вікно 3хв. Це вхід для інтерпретації
    в гіпотези/чернетки автоматизацій (Фаза D, лише з дозволу власника)."""
    res = sequences(hours=hours, window_sec=window_sec, min_support=min_support,
                    min_lift=min_lift, top=max(top, 200))
    if "error" in res:
        return res

    def _devkey(eid):   # груба «сигнатура пристрою»: домен + 3 перші токени слуга
        s = eid.split(".", 1)[-1].split("_")
        return eid.split(".", 1)[0] + ":" + "_".join(s[:3])

    actionable, automated, artifacts = [], [], []
    seen_dev = set()   # (A.eid, devkey(B)) — колапс клонів одного пристрою на B
    for c in res["candidates"]:
        item = dict(c, explain=_phrase(c))
        if c["same_device"]:
            artifacts.append(item)
        elif c["already_automated"]:
            automated.append(item)
        else:
            dk = (c["a"]["eid"], _devkey(c["b"]["eid"]))
            if dk in seen_dev:   # уже є сильніший кандидат на цей самий B-пристрій
                continue
            seen_dev.add(dk)
            actionable.append(item)
    return {
        "window_sec": res["window_sec"], "hours": hours,
        "min_support": min_support, "min_lift": min_lift,
        "files_scanned": res["files_scanned"],
        "counts": {"actionable": len(actionable), "already_automated":
                   len(automated), "sensor_artifacts": len(artifacts)},
        "actionable": actionable[:top],
        "already_automated": automated[:15],
        "sensor_artifacts": artifacts[:10],
        "note": ("actionable = поведінкові патерни без наявної автоматизації — "
                 "кандидати на пропозицію власнику. Це гіпотези, не факти."),
    }


if __name__ == "__main__":
    import json
    import sys
    fn = report
    kw = {}
    for a in sys.argv[1:]:
        if a in ("sequences", "report"):
            fn = {"sequences": sequences, "report": report}[a]
        elif "=" in a:
            k, v = a.split("=", 1)
            kw[k] = int(v) if v.isdigit() else (float(v) if v.replace(".", "").isdigit() else v)
    print(json.dumps(fn(**kw), ensure_ascii=False, indent=2))

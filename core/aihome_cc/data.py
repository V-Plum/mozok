"""Розділ «Дані» (AH-160): модель будинку, колектор поведінки і його база.

Усе тут — читання наявного: файли `house-model\\structure\\areas`, телеметрія двигуна-колектора,
файли стору `behavior\\store`. Дій три:
  * «перевірити модель» — генератор моделі в режимі dry-run (пише лише в `_generated`) і порівняння;
  * «перегенерувати з HA» — той самий генератор із `--write` (перезаписує `structure\\areas`);
  * пауза колектора — двигун закриває підписку; після зняття паузи пропущене дозаповнюється з recorder
    (до 12 год), довшу паузу колектор лише позначає розривом.
Запобіжники місця живуть у самому колекторі; звідси їх лише видно.

AH-172: налаштування збору (ролі, типи сутностей, пороги, термін зберігання) змінюються звідси й діють
без перезапуску; скорочення терміну — небезпечна дія (колектор сам прибирає файли, старші за термін,
під час щогодинного обслуговування). Перевірка цілості файлів бази й експорт зрізу нічого в базі не
змінюють. Те саме відкрито агентам через MCP (GATEWAY_TOOLS): читання — одразу, пауза й перегенерація —
через схвалення власника.
"""
from __future__ import annotations
import datetime
import glob
import gzip
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time

from . import paths

MODEL_DIR = paths.house("house-model")
BEHAVIOR_DIR = paths.house("behavior")
STATE = paths.STATE
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
DIMENSIONS = ("role", "zone", "entity", "domain", "hour", "reason", "floor", "src")
EXPORT_DIR = pathlib.Path.home() / "Downloads" / "Mozok"      # поза AIHome: експорт не потрапляє в бекапи
EXPORT_FORMATS = ("csv", "parquet")
RETENTION_MIN, RETENTION_MAX = 30, 3650
BAND_LIMITS = {"temperature": (0.05, 5.0), "humidity": (0.5, 20.0), "atmospheric_pressure": (0.1, 10.0), "battery": (1.0, 25.0)}


class DataError(Exception):
    """Текст — людині як є."""


def _load_yaml(path: pathlib.Path):
    import yaml
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:                    # noqa: BLE001 — зіпсований файл не має валити сторінку
        return None


def read_areas(directory: pathlib.Path) -> dict[str, dict]:
    """area_id → вузол зони з файлів *.yaml."""
    out = {}
    for p in sorted(directory.glob("*.yaml")):
        a = _load_yaml(p)
        if isinstance(a, dict) and a.get("area_id"):
            out[a["area_id"]] = a
    return out


def entity_map(areas: dict[str, dict]) -> dict[str, dict]:
    """entity_id → {zone, zone_name, role, name, dc, device}."""
    m = {}
    for aid, a in areas.items():
        for role, items in (a.get("entities") or {}).items():
            for it in items or []:
                eid = it.get("entity_id") if isinstance(it, dict) else None
                if eid:
                    m[eid] = {"id": eid, "name": it.get("name") or "", "zone": aid, "zone_name": a.get("name") or aid,
                              "role": role, "dc": it.get("device_class"), "device": it.get("device") or ""}
    return m


def diff_models(cur: dict[str, dict], gen: dict[str, dict]) -> dict:
    """Чим модель (cur) відрізняється від того, що зараз дав би генератор із реєстрів HA (gen)."""
    a, b = entity_map(cur), entity_map(gen)
    short = lambda e: {"id": e["id"], "name": e["name"], "zone": e["zone"], "role": e["role"]}  # noqa: E731
    out = {
        "added": [short(b[k]) for k in sorted(set(b) - set(a))],
        "removed": [short(a[k]) for k in sorted(set(a) - set(b))],
        "moved": [{"id": k, "name": b[k]["name"], "was": a[k]["zone"], "now": b[k]["zone"]}
                  for k in sorted(set(a) & set(b)) if a[k]["zone"] != b[k]["zone"]],
        "rerole": [{"id": k, "name": b[k]["name"], "was": a[k]["role"], "now": b[k]["role"]}
                   for k in sorted(set(a) & set(b)) if a[k]["zone"] == b[k]["zone"] and a[k]["role"] != b[k]["role"]],
        "areas_new": sorted(set(gen) - set(cur)),
        "areas_gone": sorted(set(cur) - set(gen)),
    }
    devs = lambda areas: {(aid, d.get("name")) for aid, x in areas.items() for d in (x.get("devices") or []) if isinstance(d, dict)}  # noqa: E731
    da, db = devs(cur), devs(gen)
    out["devices_added"], out["devices_removed"] = len(db - da), len(da - db)
    out["total"] = (len(out["added"]) + len(out["removed"]) + len(out["moved"]) + len(out["rerole"])
                    + len(out["areas_new"]) + len(out["areas_gone"]))
    return out


def _generator(root: pathlib.Path, mode: str) -> None:
    r = subprocess.run([sys.executable, str(root / "tools" / "generate_structure.py"), mode], cwd=str(root),
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=NO_WINDOW, timeout=300, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    if r.returncode != 0:
        raise DataError("Генератор моделі завершився з помилкою: "
                        + ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1][:300])


class HouseModel:
    def __init__(self, facade, log, root: pathlib.Path = MODEL_DIR, generator=_generator, states=None,
                 state_file: pathlib.Path | None = None, now=time.time):
        self.facade, self.log, self.root, self._generator, self._now = facade, log, root, generator, now
        self._states_fn = states
        self.file = state_file or STATE / "model_check.json"
        self._lock = threading.Lock()
        self._busy = False
        self._cache: tuple[float, dict] | None = None
        self._states: tuple[float, dict] | None = None
        try:
            self.last = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.last = None

    @property
    def areas_dir(self) -> pathlib.Path:
        return self.root / "structure" / "areas"

    def _areas(self) -> dict[str, dict]:
        stamp = max((p.stat().st_mtime for p in self.areas_dir.glob("*.yaml")), default=0)
        if self._cache is None or self._cache[0] != stamp:
            self._cache = (stamp, read_areas(self.areas_dir))
        return self._cache[1]

    def _ha_states(self) -> dict | None:
        """entity_id → стан у HA зараз; None — HA не відповів."""
        now = self._now()
        if self._states is None or now - self._states[0] > 60:
            try:
                rows = self._states_fn() if self._states_fn else self.facade.ops.ha.get("/api/states", 30)
                self._states = (now, {s["entity_id"]: s.get("state") for s in rows})
            except Exception:            # noqa: BLE001
                return self._states[1] if self._states else None
        return self._states[1]

    def describe(self) -> dict:
        if not self.areas_dir.is_dir():
            return {"available": False, "floors": [], "totals": {}, "check": self.last, "busy": self._busy, "root": str(self.root)}
        areas = self._areas()
        index = _load_yaml(self.root / "structure" / "index.yaml") or {}
        placed, floors = set(), []

        def node(aid):
            a = areas[aid]
            roles = {r: len(v or []) for r, v in (a.get("entities") or {}).items() if v}
            return {"id": aid, "name": a.get("name") or aid, "kind": a.get("kind") or "",
                    "risk": ((a.get("risk") or {}).get("area_level")) or "", "devices": len(a.get("devices") or []),
                    "entities": sum(roles.values()), "roles": roles}

        for f in index.get("floors") or []:
            ids = [x for x in (f.get("areas") or []) if x in areas]
            placed.update(ids)
            floors.append({"id": f.get("floor_id"), "name": f.get("name") or f.get("floor_id"), "level": f.get("level"),
                           "areas": [node(x) for x in ids]})
        rest = [x for x in areas if x not in placed]
        if rest:
            floors.append({"id": "", "name": "", "level": None, "areas": [node(x) for x in sorted(rest)]})
        roles: dict[str, int] = {}
        for f in floors:
            for a in f["areas"]:
                for r, n in a["roles"].items():
                    roles[r] = roles.get(r, 0) + n
        stamp = self._cache[0] if self._cache else 0
        states, presence = self._ha_states(), None
        if states is not None:
            presence = {"ok": 0, "unavailable": 0, "missing": 0}
            for eid in entity_map(areas):
                st = states.get(eid, "\0")
                presence["missing" if st == "\0" else "unavailable" if st in ("unavailable", "unknown") else "ok"] += 1
        return {"available": True, "presence": presence, "root": str(self.root), "changed": stamp or None, "floors": floors,
                "totals": {"areas": len(areas), "devices": sum(a["devices"] for f in floors for a in f["areas"]),
                           "entities": sum(roles.values()), "roles": dict(sorted(roles.items(), key=lambda kv: -kv[1]))},
                "check": self.last, "busy": self._busy}

    def entities(self, q: str = "", zone: str = "", role: str = "", limit: int = 200) -> dict:
        m = entity_map(self._areas()) if self.areas_dir.is_dir() else {}
        states = self._ha_states()
        q = q.strip().lower()
        rows = []
        for e in m.values():
            if zone and e["zone"] != zone or role and e["role"] != role:
                continue
            if q and q not in e["id"].lower() and q not in e["name"].lower() and q not in e["device"].lower():
                continue
            st = None if states is None else states.get(e["id"], "\0")
            rows.append({**e, "ha": "unknown" if st is None else "missing" if st == "\0"
                         else "unavailable" if st in ("unavailable", "unknown") else "ok"})
        rows.sort(key=lambda e: (e["zone"], e["role"], e["id"]))
        limit = max(1, min(int(limit), 1000))
        return {"total": len(rows), "items": rows[:limit]}

    def zone(self, aid: str) -> dict:
        """Одна зона: пристрої з їхніми сутностями (роль, чи на зв'язку) і сутності без пристрою."""
        a = (self._areas() if self.areas_dir.is_dir() else {}).get(aid)
        if a is None:
            raise DataError("Такої зони в моделі немає.")
        states = self._ha_states()

        def ha(eid):
            st = None if states is None else states.get(eid, "\0")
            return ("unknown" if st is None else "missing" if st == "\0"
                    else "unavailable" if st in ("unavailable", "unknown") else "ok")

        by_dev: dict[str, list] = {}
        for role, items in (a.get("entities") or {}).items():
            for it in items or []:
                if isinstance(it, dict) and it.get("entity_id"):
                    by_dev.setdefault(it.get("device") or "", []).append(
                        {"id": it["entity_id"], "name": it.get("name") or "", "role": role, "ha": ha(it["entity_id"])})
        devices = []
        for dv in a.get("devices") or []:
            if not isinstance(dv, dict):
                continue
            name = dv.get("name") or ""
            devices.append({"name": name, "model": " ".join(str(x) for x in (dv.get("manufacturer"), dv.get("model")) if x),
                            "entities": sorted(by_dev.pop(name, []), key=lambda e: (e["role"], e["id"]))})
        loose = sorted((e for rows in by_dev.values() for e in rows), key=lambda e: (e["role"], e["id"]))
        devices.sort(key=lambda x: x["name"].lower())
        return {"id": aid, "name": a.get("name") or aid, "kind": a.get("kind") or "",
                "risk": ((a.get("risk") or {}).get("area_level")) or "", "devices": devices, "loose": loose}

    def _run(self, mode: str, by: str) -> None:
        with self._lock:
            if self._busy:
                raise DataError("Генератор моделі вже працює. Дочекайтеся завершення.")
            self._busy = True
        try:
            self._generator(self.root, mode)
        finally:
            self._busy = False

    def check(self, by: str) -> dict:
        """Генератор у dry-run + порівняння. HA лише читається, файли моделі не змінюються."""
        self._run("--dry-run", by)
        rep = diff_models(self._areas(), read_areas(self.root / "_generated" / "areas"))
        rep["at"] = self._now()
        self.last = rep
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            self.log.warning("модель: не вдалося зберегти результат перевірки: %s", e)
        self.facade.journal.add(by, "data.model_check", True, f"Перевірка моделі будинку: розбіжностей {rep['total']}")
        return self.describe()

    def regenerate(self, by: str) -> dict:
        """Перезаписує structure/areas з реєстрів HA; курований вміст генератор зберігає сам."""
        self._run("--write", by)
        self._cache = None
        note = ""
        eng = self.facade._engine_objs.get("collector")       # AH-172: колектор бере нові зони й ролі одразу
        if eng is not None and hasattr(eng, "reload_semantics"):
            try:
                n = eng.reload_semantics()
                note = f"; колектор перечитав модель ({n} сутностей)" if n is not None else ""
            except Exception as e:       # noqa: BLE001 — модель уже записано; колектор підхопить після перезапуску
                self.log.warning("модель: колектор не перечитав семантику: %r", e)
        self.facade.journal.add(by, "data.model_regenerate", True, "Модель будинку перегенеровано з Home Assistant" + note)
        try:
            return self.check(by)
        except DataError:
            return self.describe()


def _day_of(path: str) -> str:
    return os.path.basename(path)[7:17]          # events-YYYY-MM-DD…


class BehaviorData:
    """Колектор і його стор — стан і готові зрізи."""

    def __init__(self, facade, log, store: pathlib.Path | None = None, now=time.time, collector=None):
        self.facade, self.log, self._now = facade, log, now
        self.store_dir = store or BEHAVIOR_DIR / "store"
        self._collector = collector          # модуль behavior\collector.py (константи); у тестах — підставний
        self._hourly: tuple[float, list] | None = None
        self._patterns: dict[tuple, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def _engine(self):
        eng = self.facade._engine_objs.get("collector")
        if eng is None or not hasattr(eng, "apply_settings"):
            raise DataError("Колектор вимкнено в налаштуваннях ядра.")
        if eng.module() is None:
            raise DataError("Колектор не завантажився; подробиці — в журналі ядра.")
        return eng

    def settings(self) -> dict:
        """Що можна міняти: поточне, типове й з чого вибирати."""
        eng = self._engine()
        cur = eng.snapshot(eng._C)
        model = getattr(self.facade, "model", None)
        try:
            in_model = list(((model.describe() if model else {}).get("totals") or {}).get("roles") or {})
        except Exception:                # noqa: BLE001
            in_model = []
        return {"current": cur, "defaults": eng.defaults, "changed": sorted(k for k in cur if cur[k] != eng.defaults.get(k)),
                "roles_known": sorted(set(in_model) | set(cur["roles"]) | set(eng.defaults["roles"])),
                "domains_known": sorted(set(cur["extra_domains"]) | set(eng.defaults["extra_domains"])),
                "limits": {"retention_days": [RETENTION_MIN, RETENTION_MAX], "bands": {k: list(v) for k, v in BAND_LIMITS.items()}}}

    def _purge_preview(self, days: int) -> dict:
        """Що колектор прибере сам, якщо термін стане таким (те саме правило, що в його guard: за часом зміни файла)."""
        cut = self._now() - days * 86400
        files = n = size = 0
        oldest = None
        for fp in sorted(glob.glob(str(self.store_dir / "events-*.jsonl*"))):
            try:
                st = os.stat(fp)
            except OSError:
                continue
            files += 1
            if st.st_mtime < cut:
                n, size = n + 1, size + st.st_size
            elif oldest is None:
                oldest = _day_of(fp)
        return {"files": n, "bytes": size, "of_files": files, "keeps_from": oldest}

    def plan_settings(self, patch) -> dict:
        """Перевірити зміну й сказати, що вона зробить. risk: safe | confirm | dangerous."""
        eng = self._engine()
        if not isinstance(patch, dict) or not patch:
            raise DataError("Немає змін.")
        if patch.get("reset") is True:
            patch = dict(eng.defaults)
        cur = eng.snapshot(eng._C)
        clean: dict = {}
        ident = lambda x: isinstance(x, str) and x and len(x) <= 40 and x.replace("_", "").isalnum() and x == x.lower()  # noqa: E731
        for key in ("roles", "extra_domains"):
            if key in patch:
                v = patch[key]
                if not isinstance(v, list) or len(v) > 80 or not all(ident(x) for x in v):
                    raise DataError("Список ролей або типів: лише назви з малих латинських літер, цифр і підкреслень.")
                clean[key] = sorted(set(v))
        if "retention_days" in patch:
            v = patch["retention_days"]
            if isinstance(v, bool) or not isinstance(v, int) or not RETENTION_MIN <= v <= RETENTION_MAX:
                raise DataError(f"Термін зберігання: ціле число днів від {RETENTION_MIN} до {RETENTION_MAX}.")
            clean["retention_days"] = v
        if "bands" in patch:
            v = patch["bands"]
            if not isinstance(v, dict):
                raise DataError("Пороги: потрібен об'єкт.")
            out = {}
            for k, x in v.items():
                lim = BAND_LIMITS.get(k)
                if lim is None or k not in cur["bands"] or isinstance(x, bool) or not isinstance(x, (int, float)) or not lim[0] <= x <= lim[1]:
                    raise DataError(f"Поріг «{k}»: число в дозволених межах." if lim else f"Порогу «{k}» немає.")
                out[k] = round(float(x), 3)
            clean["bands"] = {**cur["bands"], **out}
        clean = {k: v for k, v in clean.items() if v != cur.get(k)}
        extra = set(patch) - {"roles", "extra_domains", "retention_days", "bands", "reset"}
        if extra:
            raise DataError("Невідомі налаштування: " + ", ".join(sorted(extra)))
        if not clean:
            raise DataError("Немає змін.")
        dropped = sorted(set(cur["roles"]) - set(clean.get("roles", cur["roles"]))) + \
            sorted(set(cur["extra_domains"]) - set(clean.get("extra_domains", cur["extra_domains"])))
        risk, purge = "safe", None
        if dropped:
            risk = "confirm"             # події цих ролей і типів перестануть записуватись
        if "retention_days" in clean and cur["retention_days"] and clean["retention_days"] < cur["retention_days"]:
            risk, purge = "dangerous", self._purge_preview(clean["retention_days"])
        return {"clean": clean, "risk": risk, "dropped": dropped, "purge": purge,
                "retention": {"was": cur["retention_days"], "now": clean.get("retention_days", cur["retention_days"])}}

    def set_settings(self, patch, by: str, confirmed: bool = False) -> dict:
        """Застосувати зміну. Сама нічого не видаляє: скорочений термін виконує колектор під час
        щогодинного обслуговування — тому така зміна йде лише після підтвердження з назвою."""
        plan = self.plan_settings(patch)
        if plan["risk"] != "safe" and not confirmed:
            raise DataError("Потрібне підтвердження.")
        self._engine().apply_settings(plan["clean"])
        parts = []
        c = plan["clean"]
        if "roles" in c:
            parts.append("ролі: " + ", ".join(c["roles"]))
        if "extra_domains" in c:
            parts.append(f"типів сутностей: {len(c['extra_domains'])}")
        if "bands" in c:
            parts.append("пороги: " + ", ".join(f"{k}={v}" for k, v in sorted(c["bands"].items())))
        if "retention_days" in c:
            parts.append(f"термін зберігання {plan['retention']['was']} → {c['retention_days']} днів")
        self.facade.journal.add(by, "data.collector_settings", True, "Налаштування колектора: " + "; ".join(parts), c)
        return {"settings": self.settings(), "collector": self.collector()}

    def _const(self) -> dict:
        C = self._collector
        if C is None:
            eng = self.facade._engine_objs.get("collector")
            C = getattr(eng, "_C", None)
        get = lambda n, d=None: getattr(C, n, d) if C is not None else d   # noqa: E731
        return {"retention_days": get("RETENTION_DAYS"), "cap_gb": get("STORE_CAP_GB"), "free_floor_gb": get("FREE_FLOOR_GB"),
                "heartbeat_sec": get("HEARTBEAT_SEC"), "flush_sec": get("FLUSH_SEC"),
                "backfill_max_sec": get("BACKFILL_MAX_SEC"),
                "roles": sorted(get("IN_ROLES", []) or []), "energy": len(get("ENERGY", {}) or {}),
                "extra_domains": sorted(get("EXTRA_STATE_DOMAINS", []) or []),
                "bands": dict(get("BANDS", {}) or {})}

    def hourly(self, refresh: bool = False) -> list[dict]:
        """Записів на годину за останні 24 год (UTC-ключ години) — для графіка потоку."""
        now = self._now()
        if not refresh and self._hourly and now - self._hourly[0] < 600:
            return self._hourly[1]
        from . import behavior_query as q
        import duckdb
        files = sorted(glob.glob(str(self.store_dir / "events-*.jsonl*")))[-2:]   # 24 год UTC — щонайбільше два дні
        rows: dict[str, int] = {}
        if files:
            cut = datetime.datetime.fromtimestamp(now - 24 * 3600, datetime.timezone.utc).strftime("%Y-%m-%dT%H:00:00")
            con = duckdb.connect()
            try:
                for k, n in con.execute(
                        f"SELECT strftime(ts::TIMESTAMP, '%Y-%m-%dT%H'), count(*) FROM {q._src(files)} "
                        "WHERE ts::TIMESTAMP >= ?::TIMESTAMP GROUP BY 1", [cut]).fetchall():
                    rows[k] = int(n)
            finally:
                con.close()
        base = int(now // 3600) * 3600
        out = []
        for i in range(23, -1, -1):
            t = base - i * 3600
            out.append({"t": t, "n": rows.get(datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H"), 0)})
        self._hourly = (now, out)
        return out

    def heat(self, days: int = 7, refresh: bool = False) -> dict:
        """Записів за кожну годину кожного з останніх днів (місцевий час) — для теплової карти."""
        days = max(2, min(int(days), 14))
        now = self._now()
        hit = getattr(self, "_heat", None)
        if hit and not refresh and hit[0] == days and now - hit[1] < 900:
            return hit[2]
        from . import behavior_query as q
        import duckdb
        files = sorted(glob.glob(str(self.store_dir / "events-*.jsonl*")))[-(days + 1):]
        today = datetime.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
        first = today - datetime.timedelta(days=days - 1)
        grid = [[None] * 24 for _ in range(days)]
        cur_h = int((now - first.timestamp()) // 3600)
        for k in range(min(cur_h + 1, days * 24)):
            grid[k // 24][k % 24] = 0
        if files:
            con = duckdb.connect()
            try:
                for epoch, n in con.execute(
                        f"SELECT CAST(floor(epoch(ts::TIMESTAMP) / 3600) AS BIGINT), count(*) FROM {q._src(files)} "
                        "WHERE epoch(ts::TIMESTAMP) >= ? GROUP BY 1", [first.astimezone(datetime.timezone.utc).timestamp()]).fetchall():
                    k = int((epoch * 3600 - first.timestamp()) // 3600)
                    if 0 <= k < days * 24 and grid[k // 24][k % 24] is not None:
                        grid[k // 24][k % 24] = int(n)
            finally:
                con.close()
        out = {"days": [(first + datetime.timedelta(days=i)).timestamp() for i in range(days)], "values": grid}
        self._heat = (days, now, out)
        return out

    def collector(self) -> dict:
        st = (self.facade.status().get("engines") or {}).get("collector")
        eng = self.facade._engine_objs.get("collector")
        pause = getattr(eng, "pause_info", None)
        try:
            hourly = self.hourly()
        except Exception as e:           # noqa: BLE001
            self.log.warning("дані: графік потоку: %r", e)
            hourly = []
        return {"enabled": eng is not None, "installed": paths.house("behavior", "collector.py").is_file(), "health": (st or {}).get("health"), "last_error": (st or {}).get("last_error"),
                "telemetry": (self.facade.telemetry() or {}).get("collector") or {}, "paused": pause() if pause else None,
                "settings": self._const(), "hourly": hourly}

    def set_pause(self, on: bool, by: str) -> dict:
        eng = self.facade._engine_objs.get("collector")
        if eng is None or not hasattr(eng, "set_pause"):
            raise DataError("Колектор вимкнено в налаштуваннях ядра.")
        eng.set_pause(on, by)
        self.facade.journal.add(by, "data.collector_pause", True, "Колектор поставлено на паузу" if on else "Колектор знято з паузи")
        return self.collector()

    def store(self) -> dict:
        files = sorted(glob.glob(str(self.store_dir / "events-*.jsonl*")))
        days: dict[str, int] = {}
        for f in files:
            try:
                days[_day_of(f)] = days.get(_day_of(f), 0) + os.path.getsize(f)
            except OSError:
                pass
        other = 0
        for f in glob.glob(str(self.store_dir / "*")):
            if f not in files and os.path.isfile(f):
                other += os.path.getsize(f)
        keys = sorted(days)
        done = [days[k] for k in keys[:-1]][-7:]      # сьогоднішній файл ще не стиснено — у середнє не йде
        avg = round(sum(done) / len(done)) if done else 0
        try:
            du = shutil.disk_usage(self.store_dir)
            free, total = du.free, du.total
        except OSError:
            free = total = None
        c = self._const()
        return {"dir": str(self.store_dir), "files": len(files), "bytes": sum(days.values()), "other_bytes": other,
                "oldest": keys[0] if keys else None, "newest": keys[-1] if keys else None, "days_count": len(keys),
                "today_bytes": days[keys[-1]] if keys else 0, "avg_day_bytes": avg,
                "days": [{"day": k, "bytes": days[k]} for k in keys[-91:]],
                "verified": getattr(self, "_verified", None), "verifying": getattr(self, "_verifying", False),
                "export_dir": str(EXPORT_DIR),
                "free_bytes": free, "disk_bytes": total, "retention_days": c["retention_days"],
                "cap_bytes": int(c["cap_gb"] * 1e9) if c["cap_gb"] else None,
                "free_floor_bytes": int(c["free_floor_gb"] * 1e9) if c["free_floor_gb"] else None,
                "year_bytes": avg * 365 if avg else None}

    def verify(self, by: str) -> dict:
        """Перевірка цілості: кожен файл читається до кінця (у стиснених це звіряє контрольну суму), останній
        рядок має бути цілим JSON; окремо — дні, за які файла немає. Нічого не змінює."""
        with self._lock:
            if getattr(self, "_verifying", False):
                raise DataError("Перевірка вже триває.")
            self._verifying = True
        try:
            files = sorted(glob.glob(str(self.store_dir / "events-*.jsonl*")))
            bad, lines_all, size = [], 0, 0
            for fp in files:
                name = os.path.basename(fp)
                try:
                    size += os.path.getsize(fp)
                    opener = gzip.open if fp.endswith(".gz") else open
                    n, last = 0, b""
                    with opener(fp, "rb") as fh:
                        for line in fh:
                            if line.strip():
                                n, last = n + 1, line
                    if n:
                        json.loads(last)
                    lines_all += n
                    if not n:
                        bad.append({"file": name, "error": "empty"})
                except (OSError, EOFError, ValueError, gzip.BadGzipFile) as e:
                    bad.append({"file": name, "error": "json" if isinstance(e, ValueError) and not isinstance(e, gzip.BadGzipFile) else "read",
                                "detail": str(e)[:160]})
            days = sorted({_day_of(f) for f in files})
            missing = []
            if days:
                try:
                    d0, d1 = (datetime.date.fromisoformat(x) for x in (days[0], days[-1]))
                    have = set(days)
                    missing = [(d0 + datetime.timedelta(days=i)).isoformat() for i in range((d1 - d0).days)
                               if (d0 + datetime.timedelta(days=i)).isoformat() not in have]
                except ValueError:
                    pass
            rep = {"at": self._now(), "files": len(files), "records": lines_all, "bytes": size, "bad": bad,
                   "missing_days": missing, "ok": not bad}
            self._verified = rep
            self.facade.journal.add(by, "data.store_verify", not bad,
                                    f"Перевірка бази: файлів {len(files)}, пошкоджених {len(bad)}, днів без файла {len(missing)}")
            return rep
        finally:
            self._verifying = False

    def export(self, hours: int, zone: str, role: str, fmt: str, by: str, out_dir: pathlib.Path | None = None) -> dict:
        """Записи за період (за потреби — однієї зони й ролі) у файл CSV або Parquet у теці завантажень.
        База лише читається."""
        if fmt not in EXPORT_FORMATS:
            raise DataError("Формат: csv або parquet.")
        hours = max(1, min(int(hours), 24 * 90))
        for v in (zone, role):
            if v and not (len(v) <= 60 and v.replace("_", "").isalnum()):
                raise DataError("Зона й роль: лише ідентифікатори з моделі.")
        from . import behavior_query as q
        import duckdb
        now = self._now()
        cut_day = datetime.datetime.fromtimestamp(now - hours * 3600, datetime.timezone.utc).strftime("%Y-%m-%d")
        files = [f for f in sorted(glob.glob(str(self.store_dir / "events-*.jsonl*"))) if _day_of(f) >= cut_day]
        if not files:
            raise DataError("За цей період у базі немає файлів.")
        conds, params = ["ts::TIMESTAMP >= ?::TIMESTAMP"], [datetime.datetime.fromtimestamp(now - hours * 3600, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")]
        if zone:
            conds.append("zone = ?"); params.append(zone)
        if role:
            conds.append("role = ?"); params.append(role)
        folder = out_dir or EXPORT_DIR
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S")
        name = "-".join(x for x in ("mozok-events", stamp, f"{hours}h", zone, role) if x) + "." + fmt
        target = folder / name
        lit = str(target).replace("\\", "/").replace("'", "''")
        con = duckdb.connect()
        try:
            sel = f"SELECT * FROM {q._src(files)} WHERE {' AND '.join(conds)} ORDER BY ts"
            n = con.execute(f"SELECT count(*) FROM ({sel})", params).fetchone()[0]
            if not n:
                raise DataError("За цими умовами записів немає — файл не створено.")
            opts = "(FORMAT PARQUET)" if fmt == "parquet" else "(FORMAT CSV, HEADER)"
            con.execute(f"COPY ({sel}) TO '{lit}' {opts}", params)
        except duckdb.Error as e:
            raise DataError("Не вдалося записати файл: " + str(e)[:200]) from e
        finally:
            con.close()
        self.facade.journal.add(by, "data.store_export", True, f"Експорт бази: {n} записів у {target}")
        return {"file": str(target), "dir": str(folder), "records": int(n), "bytes": target.stat().st_size}

    def slice(self, dimension: str, hours: int, zone: str = "", role: str = "", top: int = 20) -> dict:
        if dimension not in DIMENSIONS:
            raise DataError("Невідомий зріз.")
        hours = max(1, min(int(hours), 24 * 90))
        r = self.facade.query_behavior(dimension, hours, max(1, min(int(top), 100)), zone or None, role or None)
        if r.get("error"):
            raise DataError("Не вдалося прочитати стор: " + str(r["error"])[:200])
        return r

    def patterns(self, hours: int = 168, exclude_automated: bool = True, refresh: bool = False) -> dict:
        hours = max(24, min(int(hours), 24 * 60))
        key = (hours, bool(exclude_automated))
        now = self._now()
        hit = self._patterns.get(key)
        if hit and not refresh and now - hit[0] < 1800:
            return hit[1]
        with self._lock:                 # важкий запит — по одному
            r = self.facade.behavior_patterns(hours=hours, top=30, exclude_automated=bool(exclude_automated))
        if isinstance(r, dict) and r.get("error"):
            raise DataError("Не вдалося порахувати патерни: " + str(r["error"])[:200])
        r["at"] = now
        self._patterns[key] = (now, r)
        return r


# ---- інструменти MCP для агентів (AH-172): шлюз agent_gateway підключає цей каталог ----
GATEWAY_TOOLS: dict[str, dict] = {
    "data_model": {"read": True, "description": "Модель будинку: поверхи, зони (тип, ризик, скільки пристроїв і сутностей за ролями), "
                                                "скільки сутностей на зв'язку, результат останньої звірки з Home Assistant.",
                   "params": {}},
    "data_model_zone": {"read": True, "description": "Одна зона моделі (id з data_model): пристрої з їхніми сутностями, ролями й станом зв'язку.",
                        "params": {"zone": "string"}},
    "data_model_entities": {"read": True, "description": "Пошук сутностей у моделі будинку: за текстом, зоною, роллю.",
                            "params": {"q": "string?", "zone": "string?", "role": "string?", "limit": "integer?"}},
    "data_collector": {"read": True, "description": "Колектор поведінки: чи збирає, пауза, лічильники потоку й причини відсіву, "
                                                    "що збирається (ролі, типи, пороги, термін зберігання).",
                       "params": {}},
    "data_store": {"read": True, "description": "База поведінки: розмір, дні, місце на диску, результат останньої перевірки цілості.",
                   "params": {}},
    "data_slice": {"read": True, "description": "Зріз бази поведінки: лічильники записів за виміром (role, zone, entity, domain, hour, reason, "
                                                "floor, src) за останні hours годин, за потреби лише однієї зони й ролі.",
                   "params": {"dimension": "string", "hours": "integer?", "zone": "string?", "role": "string?", "top": "integer?"}},
    "data_heat": {"read": True, "description": "Записів у базі поведінки за кожну годину кожного з останніх днів (2…14), місцевий час.",
                  "params": {"days": "integer?"}},
    "data_model_check": {"description": "Звірити модель будинку з Home Assistant: генератор у пробному режимі, файли моделі не змінюються. "
                                        "Виконується одразу, триває до кількох хвилин.",
                         "params": {}},
    "data_model_regenerate": {"description": "Переписати файли зон моделі з реєстрів Home Assistant (вписане вручну зберігається). "
                                             "Потребує схвалення.",
                              "params": {}},
    "data_collector_pause": {"description": "Поставити колектор поведінки на паузу або зняти з неї. Пауза потребує схвалення, зняття — ні.",
                             "params": {"paused": "boolean"}},
}


def _opt_int(args: dict, key: str, default: int) -> int:
    v = args.get(key, default)
    if isinstance(v, bool) or not isinstance(v, int):
        raise DataError(f"Параметр «{key}»: ціле число.")
    return v


def _opt_str(args: dict, key: str) -> str:
    v = args.get(key, "")
    if v is None:
        return ""
    if not isinstance(v, str) or len(v) > 100:
        raise DataError(f"Параметр «{key}»: рядок.")
    return v.strip()


def gateway_read(facade, tool: str, args: dict):
    m, b = facade.model, facade.behavior
    if tool == "data_model":
        x = m.describe()
        chk = x.get("check")
        return {"available": x["available"], "totals": x.get("totals"), "presence": x.get("presence"), "floors": x.get("floors"),
                "check": None if not chk else {"at": chk.get("at"), "total": chk.get("total"), "added": len(chk.get("added") or []),
                                                "removed": len(chk.get("removed") or []), "moved": len(chk.get("moved") or []),
                                                "rerole": len(chk.get("rerole") or []), "areas_new": chk.get("areas_new"),
                                                "areas_gone": chk.get("areas_gone")}}
    if tool == "data_model_zone":
        return m.zone(_opt_str(args, "zone"))
    if tool == "data_model_entities":
        return m.entities(_opt_str(args, "q"), _opt_str(args, "zone"), _opt_str(args, "role"), max(1, min(_opt_int(args, "limit", 100), 300)))
    if tool == "data_collector":
        x = b.collector()
        return {k: x[k] for k in ("enabled", "health", "last_error", "telemetry", "paused", "settings")}
    if tool == "data_store":
        x = b.store()
        x["days"] = x["days"][-14:]
        return x
    if tool == "data_slice":
        return b.slice(_opt_str(args, "dimension") or "role", _opt_int(args, "hours", 24), _opt_str(args, "zone"), _opt_str(args, "role"),
                       _opt_int(args, "top", 20))
    if tool == "data_heat":
        return b.heat(_opt_int(args, "days", 7))
    raise DataError(f"Інструмента «{tool}» немає.")


def gateway_plan(facade, tool: str, args: dict) -> tuple[dict, str, str, str, str]:
    """(чисті параметри, risk, назва, ціль, пояснення) — як у AgentGateway._plan."""
    if tool == "data_model_check":
        return {}, "safe", "Перевірити модель будинку", "модель будинку", "Генератор у пробному режимі; файли моделі не змінюються."
    if tool == "data_model_regenerate":
        return ({}, "confirm", "Перегенерувати модель будинку", str(facade.model.root),
                "Файли зон буде переписано з реєстрів Home Assistant: пристрої й сутності — заново, вписане вручну "
                "(ризики, типи зон, нотатки) генератор зберігає. Home Assistant лише читається.")
    if tool == "data_collector_pause":
        if not isinstance(args.get("paused"), bool):
            raise DataError("Параметр «paused»: потрібно true або false.")
        if args["paused"]:
            return ({"paused": True}, "confirm", "Поставити колектор на паузу", "Колектор подій",
                    "Колектор перестане записувати події дому. Після зняття паузи пропущене дозаповниться з історії "
                    "Home Assistant, якщо пауза тривала до 12 годин; довша пауза лишиться в даних розривом.")
        return {"paused": False}, "safe", "Зняти колектор з паузи", "Колектор подій", "Колектор знову записуватиме події."
    raise DataError(f"Інструмента «{tool}» немає.")


def gateway_execute(facade, tool: str, args: dict, actor: str) -> str:
    if tool == "data_model_check":
        chk = facade.model.check(actor).get("check") or {}
        return f"Розбіжностей із Home Assistant: {chk.get('total', 0)}. Подробиці — data_model."
    if tool == "data_model_regenerate":
        chk = facade.model.regenerate(actor).get("check") or {}
        return f"Модель перегенеровано. Розбіжностей після цього: {chk.get('total', 0)}."
    if tool == "data_collector_pause":
        facade.behavior.set_pause(args["paused"], actor)
        return "Колектор поставлено на паузу." if args["paused"] else "Колектор знято з паузи."
    raise DataError(f"Інструмента «{tool}» немає.")


def gateway_rule(tool: str, clean: dict, title: str, target: str) -> dict | None:
    """Сталий дозвіл: лише на паузу колектора. Перегенерацію моделі власник схвалює щоразу."""
    if tool == "data_collector_pause" and clean.get("paused"):
        return {"key": "data_collector_pause", "title": title, "target": target}
    return None

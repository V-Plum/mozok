"""«Пульс дому» (AH-173): числа й короткі ряди для графічного «Огляду».

Чотири джерела, усі — лише читання:
  * поточні стани Home Assistant (енергія, батарея, авто, погода — за `vitals` у config.yaml; люди й увімкнене
    світло — автоматично);
  * історія Home Assistant за добу (`/api/history/period`), стиснута до 96 відрізків по 15 хв;
  * цей комп'ютер: процесор, пам'ять, диск — вимірює сам модуль раз на хвилину (без сторонніх бібліотек);
  * стрічка загального стану: що показував «Огляд» за останню добу (пишеться при зміні й раз на 10 хв).
Чого немає в конфізі або в HA — того просто немає у відповіді; інтерфейс такі картки не малює.
"""
from __future__ import annotations
import ctypes
import datetime
import json
import os
import pathlib
import shutil
import threading
import time
import urllib.parse

from . import paths

STATE = paths.STATE
BUCKETS, STEP = 96, 900                  # 24 год по 15 хв
HEALTH_KEEP = 7 * 86400


def _f(v):
    try:
        x = float(v)
        return x if x == x and abs(x) != float("inf") else None
    except (TypeError, ValueError):
        return None


def bucketize(rows: list, start: float, buckets: int = BUCKETS, step: int = STEP) -> list:
    """Зміни стану [(ts, value)] → середнє, зважене часом, у кожному відрізку; до першого значення — None."""
    rows = sorted((t, v) for t, v in rows if v is not None)
    out, i, cur = [], 0, None
    while i < len(rows) and rows[i][0] <= start:
        cur = rows[i][1]
        i += 1
    for b in range(buckets):
        t0 = start + b * step
        t1, t, acc, dur = t0 + step, t0, 0.0, 0.0
        while i < len(rows) and rows[i][0] < t1:
            if cur is not None:
                acc += cur * (rows[i][0] - t)
                dur += rows[i][0] - t
            t, cur = rows[i][0], rows[i][1]
            i += 1
        if cur is not None:
            acc += cur * (t1 - t)
            dur += t1 - t
        out.append(round(acc / dur, 2) if dur > 0 else None)
    return out


class _FILETIME(ctypes.Structure):
    _fields_ = [("lo", ctypes.c_uint32), ("hi", ctypes.c_uint32)]


class _MEM(ctypes.Structure):
    _fields_ = [("len", ctypes.c_uint32), ("load", ctypes.c_uint32), ("total", ctypes.c_uint64), ("avail", ctypes.c_uint64),
                ("a", ctypes.c_uint64), ("b", ctypes.c_uint64), ("c", ctypes.c_uint64), ("d", ctypes.c_uint64), ("e", ctypes.c_uint64)]


def _cpu_times():
    idle, kern, user = _FILETIME(), _FILETIME(), _FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
        return None
    n = lambda f: (f.hi << 32) | f.lo    # noqa: E731
    return n(idle), n(kern) + n(user)


def machine_sample(prev=None):
    """(зразок, лічильники) — частка процесора між двома викликами, пам'ять і диск зараз."""
    out = {"cpu": None, "mem": None, "mem_total": None, "disk": None, "disk_free": None, "disk_total": None}
    cur = None
    try:
        cur = _cpu_times()
        if cur and prev and cur[1] > prev[1]:
            out["cpu"] = round(100 * (1 - (cur[0] - prev[0]) / (cur[1] - prev[1])), 1)
        m = _MEM()
        m.len = ctypes.sizeof(_MEM)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            out["mem"], out["mem_total"] = float(m.load), int(m.total)
    except (AttributeError, OSError):
        pass
    try:
        du = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
        out["disk"], out["disk_free"], out["disk_total"] = round(100 * du.used / du.total, 1), du.free, du.total
    except OSError:
        pass
    return out, cur


class Vitals:
    def __init__(self, facade, log, ha=None, config: dict | None = None, now=time.time, sampler=machine_sample,
                 health_file: pathlib.Path | None = None, thread: bool = True):
        self.facade, self.log, self._ha, self._now, self._sampler = facade, log, ha, now, sampler
        self.base = config if config is not None else (facade.config.get("vitals", {}) or {})
        self.file = health_file or STATE / "health_history.json"
        self._lock = threading.Lock()
        self._states: tuple[float, dict] | None = None
        self._hist: tuple[float, float, dict] | None = None
        self._machine: list[tuple[float, dict]] = []
        self._prev = None
        self.machine_file = self.file.with_name("machine_history.json")   # доба зразків переживає перезапуск ядра
        try:
            self._machine = [(float(t), dict(x)) for t, x in json.loads(self.machine_file.read_text(encoding="utf-8"))
                             if t > self._now() - 86400]
        except (OSError, ValueError, TypeError):
            pass
        try:
            self._health = [tuple(x) for x in json.loads(self.file.read_text(encoding="utf-8"))]
        except (OSError, ValueError):
            self._health = []
        if thread:
            threading.Thread(target=self._loop, daemon=True, name="vitals").start()

    @property
    def cfg(self) -> dict:
        """Стандартні показники з config.yaml і поверх них — адаптація цього дому (AH-197)."""
        layer = getattr(self.facade, "adapt", None)
        return layer.vitals(self.base) if layer is not None else self.base

    @property
    def ha(self):
        return self._ha or self.facade.ops.ha

    # ---- цей комп'ютер ----
    def sample_machine(self) -> None:
        s, self._prev = self._sampler(self._prev)
        with self._lock:
            self._machine.append((self._now(), s))
            cut = self._now() - 86400
            while self._machine and self._machine[0][0] < cut:
                self._machine.pop(0)
            rows = list(self._machine)
        try:
            self.machine_file.write_text(json.dumps(rows), encoding="utf-8")
        except OSError as e:
            self.log.debug("пульс: історія комп'ютера: %s", e)

    def _loop(self):
        while True:
            try:
                self.sample_machine()
            except Exception as e:       # noqa: BLE001
                self.log.debug("пульс: зразок комп'ютера: %r", e)
            time.sleep(60)

    def machine(self) -> dict | None:
        with self._lock:
            rows = list(self._machine)
        if not rows:
            return None
        last = rows[-1][1]
        start = int(self._now() // STEP) * STEP - (BUCKETS - 1) * STEP
        series = lambda k: bucketize([(t, s[k]) for t, s in rows], start)   # noqa: E731
        return {**last, "t0": start, "step": STEP, "cpu_series": series("cpu"), "mem_series": series("mem")}

    # ---- стрічка стану ----
    def note_health(self, state: str, problems: int) -> None:
        now = self._now()
        with self._lock:
            last = self._health[-1] if self._health else None
            if last and last[1] == state and last[2] == problems and now - last[0] < 600:
                return
            self._health.append((round(now), state, problems))
            self._health = [h for h in self._health if h[0] > now - HEALTH_KEEP]
            rows = list(self._health)
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(json.dumps(rows), encoding="utf-8")
        except OSError as e:
            self.log.debug("пульс: історія стану: %s", e)

    def health(self, hours: int = 24) -> list[dict]:
        """Відрізки однакового стану за останні години: [{t0, t1, state, problems}]; де записів не було — 'unknown'."""
        now = self._now()
        start = now - hours * 3600
        with self._lock:
            rows = list(self._health)
        segs: list[dict] = []

        def add(t0, t1, state, n):
            t0 = max(t0, start)
            if t1 <= t0:
                return
            if segs and segs[-1]["state"] == state and segs[-1]["problems"] == n and abs(segs[-1]["t1"] - t0) < 1:
                segs[-1]["t1"] = t1
            else:
                segs.append({"t0": t0, "t1": t1, "state": state, "problems": n})

        edge = start
        for k, (t, st, n) in enumerate(rows):
            nxt = rows[k + 1][0] if k + 1 < len(rows) else now
            end = min(nxt, t + 1500)             # запис діє до наступного, але не довше двох тактів із запасом
            if end <= start:
                continue
            if t > edge:
                add(edge, t, "unknown", 0)
            add(t, end, st, n)
            edge = max(edge, end)
        if edge < now:
            add(edge, now, "unknown", 0)
        return segs

    # ---- Home Assistant ----
    def _all(self) -> dict | None:
        now = self._now()
        if self._states is None or now - self._states[0] > 20:
            try:
                self._states = (now, {s["entity_id"]: s for s in self.ha.get("/api/states", 20)})
            except Exception:            # noqa: BLE001
                if self._states is None or now - self._states[0] > 300:
                    return None
        return self._states[1]

    def _history(self, entities: list[str]) -> dict:
        """entity_id → 96 значень за добу; кеш до наступної чверті години, але не довше 5 хв."""
        now = self._now()
        start = int(now // STEP) * STEP - (BUCKETS - 1) * STEP
        if self._hist and self._hist[1] == start and now - self._hist[0] < 300 and set(entities) <= set(self._hist[2]):
            return self._hist[2]
        iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")  # noqa: E731
        out = {e: [None] * BUCKETS for e in entities}
        if entities:
            path = (f"/api/history/period/{urllib.parse.quote(iso(start - 3600))}?end_time={urllib.parse.quote(iso(now))}"
                    f"&filter_entity_id={','.join(entities)}&minimal_response&no_attributes")
            try:
                for rows in self.ha.get(path, 60) or []:
                    if not rows:
                        continue
                    eid = rows[0].get("entity_id")
                    pts = [(datetime.datetime.fromisoformat(r["last_changed"]).timestamp(), _f(r.get("state"))) for r in rows if r.get("last_changed")]
                    if eid in out:
                        out[eid] = bucketize(pts, start)
            except Exception as e:       # noqa: BLE001
                self.log.warning("пульс: історія HA: %r", e)
                if self._hist:
                    return self._hist[2]
        self._hist = (now, start, out)
        return out

    def describe(self) -> dict:
        now = self._now()
        start = int(now // STEP) * STEP - (BUCKETS - 1) * STEP
        out = {"at": now, "t0": start, "step": STEP, "machine": self.machine(), "health": self.health(),
               "power": None, "battery": None, "car": None, "weather": None, "people": [], "lights_on": None, "ha": False}
        st = self._all()
        if st is None:
            return out
        out["ha"] = True
        val = lambda e: _f((st.get(e) or {}).get("state")) if e else None   # noqa: E731
        p = self.cfg.get("power") or {}
        car = self.cfg.get("car") or {}
        want = [e for e in (p.get("load"), p.get("grid"), p.get("solar"), p.get("battery_soc"), car.get("level")) if e]
        hist = self._history(want)
        series = lambda e: hist.get(e) if e else None   # noqa: E731
        if p.get("load") or p.get("grid"):
            load = series(p.get("load")) or []
            kwh = round(sum(x for x in load if x is not None) * STEP / 3600 / 1000, 1) if load else None
            out["power"] = {"unit": "W", "load": val(p.get("load")), "grid": val(p.get("grid")), "solar": val(p.get("solar")),
                            "load_series": series(p.get("load")), "grid_series": series(p.get("grid")), "solar_series": series(p.get("solar")),
                            "load_kwh_24h": kwh, "has_solar": bool(p.get("solar"))}
        if p.get("battery_soc"):
            out["battery"] = {"soc": val(p["battery_soc"]), "power": val(p.get("battery_power")), "series": series(p["battery_soc"])}
        if car.get("level"):
            ch = (st.get(car.get("charging")) or {}).get("state") if car.get("charging") else None
            out["car"] = {"name": car.get("name") or "", "level": val(car["level"]), "charging": ch, "series": series(car["level"])}
        w = st.get(self.cfg.get("weather") or "")
        if w:
            out["weather"] = {"condition": w.get("state"), "temp": _f((w.get("attributes") or {}).get("temperature")),
                              "humidity": _f((w.get("attributes") or {}).get("humidity"))}
        out["people"] = sorted(({"name": (s.get("attributes") or {}).get("friendly_name") or e.split(".", 1)[1], "home": s.get("state") == "home"}
                                for e, s in st.items() if e.startswith("person.")), key=lambda x: (not x["home"], x["name"]))
        lights = [s for e, s in st.items() if e.startswith("light.") and s.get("state") in ("on", "off")]
        out["lights_on"] = {"on": sum(1 for s in lights if s["state"] == "on"), "total": len(lights)}
        return out

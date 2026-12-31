"""Здоров'я пристроїв із прогнозом (AH-208): батарейки з датою заміни, пристрої, що замовкли, ослаблі ланки Zigbee.

Лише читає. Навантаження на Zigbee2MQTT — жодного: усе береться з того, що він і так публікує.
  * рівні батарейок — чинні стани Home Assistant, нахил розряду — його ж добова статистика (раз на добу одним запитом);
  * «коли востаннє чули» пристрій Zigbee — лічильник повідомлень у звіті `bridge/health` (раз на 10 хв, отримує radio.py):
    лічильник виріс — пристрій живий. Для решти пристроїв — коли всі їхні сутності стали недоступні;
  * якість ланок — число linkquality в повідомленнях, які пристрої й так шлють; зберігається лише середнє за добу.

Прогноз чесний у своїх межах: розряд рахується від останньої заміни за останні WINDOW днів, і лише коли він помітний.
На річній історії справжнього дому (17 замін) датчики з плавним розрядом за місяць до кінця давали похибку до третини
строку; батарейка, що тримає 100 % і гасне за день, прогнозу не має — вікно так і каже, а не вигадує дату.
"""
from __future__ import annotations
import datetime
import json
import pathlib
import re
import statistics
import threading
import time

from . import ha_tools as ht, paths
from .engines.base import Engine

GROUP = "ha"
TICK = 900
SLOW = 3600                       # реєстри Home Assistant
DAILY = 86400                     # статистика розряду
RETRY = 1800
EMPTY, LOW, SOON_DAYS, FAR_DAYS = 10, 20, 30, 120
HISTORY, WINDOW = 200, 60         # днів
REPLACED = 25                     # стрибок рівня вгору, який означає нову батарейку
CHARGED = 4                       # стільки стрибків за WINDOW — це акумулятор, який заряджають, а не батарейка
SILENT_BATTERY, SILENT_MAINS = 3 * 86400, 86400
LQI_KEEP, LQI_WEAK, LQI_DROP = 40, 40, 0.6
MANY = 3                          # більше проблем одразу — одне сповіщення
_STATE = paths.STATE / "device_health.json"
_IEEE = re.compile(r"^zigbee2mqtt_(0x[0-9a-f]{16})$")
_LQI = re.compile(rb'"linkquality"\s*:\s*(\d{1,3})\b')
_QTY = re.compile(r"^(\d{1,2})\s*[x×х*]\s*(.+)$", re.I)


class DeviceError(Exception):
    """Текст для людини."""


def _clip(v, limit: int = 60) -> str:
    """Чужа назва: один рядок без керівних символів і лапок-ялинок."""
    s = "".join(c for c in str(v or "") if c.isprintable() and c not in "«»").strip()
    return s[:limit] + ("…" if len(s) > limit else "")


def _pct(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if 0 <= x <= 100 else None


def _jumps(days: list[tuple[float, float]]) -> list[int]:
    """Місця, де рівень піднявся й лишився вищим: порівнюємо по три доби, щоб один хибний замір не рахувався заміною."""
    out: list[int] = []
    for i in range(1, len(days)):
        before, after = [x[1] for x in days[max(0, i - 3):i]], [x[1] for x in days[i:i + 3]]
        if statistics.median(after) - statistics.median(before) >= REPLACED and (not out or days[i][0] - days[out[-1]][0] > 5):
            out.append(max(range(i, min(i + 3, len(days))), key=lambda j: days[j][1] - days[j - 1][1]))      # медіана спрацьовує на добу раніше за сам стрибок
    return out


def forecast(days: list[tuple[float, float]], today: float, level: float | None = None) -> dict:
    """days — [(номер доби, середній рівень)] від найстарішої. → {days: через скільки сяде | None, replaced: доба заміни | None,
    charged: це акумулятор, dead: рівень ніколи не був вищим за 0 (датчик його не міряє)}."""
    out = {"days": None, "replaced": None, "charged": False, "dead": bool(days) and max(x[1] for x in days) <= 0}
    jumps = _jumps(days)
    if sum(days[i][0] >= today - WINDOW for i in jumps) >= CHARGED:
        return dict(out, charged=True)
    if jumps:
        out["replaced"], days = days[jumps[-1]][0], days[jumps[-1]:]
    near = [x for x in days if x[0] >= today - WINDOW]
    if len(near) < 14 or near[-1][0] < today - 7:
        return out
    slopes = [(b[1] - a[1]) / (b[0] - a[0]) for i, a in enumerate(near) for b in near[i + 1:] if b[0] - a[0] >= 7]
    slope = statistics.median(slopes) if slopes else 0.0
    last = statistics.median(x[1] for x in near[-3:])
    if statistics.median(x[1] for x in near[:3]) - last < 5 or slope > -0.05:
        return out                               # розряд непомітний: дати не вигадуємо
    left = ((last if level is None else min(level, last + 5)) - EMPTY) / -slope
    return dict(out, days=max(0, round(left))) if left <= FAR_DAYS else out


class DeviceHealth(Engine):
    name = "device_health"

    def __init__(self, facade, log, state: pathlib.Path = _STATE, now=time.time):
        super().__init__(facade, log, TICK)
        self._file, self._now = state, now
        self._lock = threading.RLock()
        try:
            raw = json.loads(state.read_text(encoding="utf-8"))
            raw = raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            raw = {}

        def part(key):
            return raw[key] if isinstance(raw.get(key), dict) else {}
        self._heard: dict[str, list] = {k: v for k, v in part("heard").items() if isinstance(v, list) and len(v) == 2 and all(isinstance(x, (int, float)) for x in v)}      # ieee → [коли чули, лічильник]
        self._gone: dict[str, float] = {k: v for k, v in part("gone").items() if isinstance(v, (int, float))}      # пристрій → відколи недоступний увесь
        self._lqi: dict[str, dict[str, list]] = {k: {d: x for d, x in v.items() if isinstance(x, list) and len(x) == 2 and d.isdigit()} for k, v in part("lqi").items() if isinstance(v, dict)}      # ieee → доба → [сума, скільки]
        self._types: dict[str, str] = {k: v for k, v in part("types").items() if isinstance(v, str)}
        self._muted: dict[str, dict] = {k: v for k, v in part("muted").items() if isinstance(v, dict)}
        self._level: dict[str, float] = {k: v for k, v in part("level").items() if isinstance(v, (int, float))}      # останній відомий рівень: замовклий пристрій його вже не каже
        self._report_at = 0.0                     # час останнього звіту моста
        self._names: dict[str, str] = {}          # назва в Zigbee2MQTT → ieee
        self._devices: dict[str, dict] = {}
        self._reg_at = self._stat_at = 0.0
        self._fc: dict[str, dict] = {}            # сутність → прогноз
        self._has_stats = True
        self.confirmed: dict[str, str] = {}
        self._view: dict = {"batteries": [], "silent": [], "links": []}
        self._at: float | None = None
        self.error = ""

    # ---- повідомлення Zigbee2MQTT: з потоку адаптера MQTT, через radio.py ----
    def on_health(self, report: dict) -> None:
        at = float(report["response_time"]) / 1000
        with self._lock:
            if at <= self._report_at:
                return
            self._report_at = at
            for ieee, d in (report.get("devices") or {}).items():
                n, was = int(d.get("messages") or 0), self._heard.get(ieee)
                if was is None:
                    self._heard[ieee] = [at, n]              # відлік мовчання — від першого звіту, який ми бачили
                elif n != was[1]:                            # менше — міст перезапустився, і лічильник почався з нуля
                    self._heard[ieee] = [at if n > was[1] or n else was[0], n]

    def on_payload(self, name: str, payload: bytes) -> None:
        m = _LQI.search(payload)
        ieee = self._names.get(name) if m else None
        if ieee is None:
            return
        day = str(int(self._now() // 86400))
        with self._lock:
            row = self._lqi.setdefault(ieee, {}).setdefault(day, [0, 0])
            row[0] += int(m[1])
            row[1] += 1

    # ---- Home Assistant ----
    def _registry(self, states: dict) -> None:
        areas, devices, ents = ht._ws({"type": "config/area_registry/list"}, {"type": "config/device_registry/list"}, {"type": "config/entity_registry/list"})
        rooms = {a["area_id"]: a["name"] for a in areas or []}
        by: dict[str, list] = {}
        for e in ents or []:
            if e.get("device_id") and not e.get("disabled_by"):
                by.setdefault(e["device_id"], []).append(e)
        out, names = {}, {}
        for d in devices or []:
            if d.get("disabled_by"):
                continue
            ieee = next((m[1] for i in d.get("identifiers") or [] if len(i) == 2 and (m := _IEEE.match(str(i[1])))), None)
            mine = by.get(d["id"], [])
            level = low = kind = None
            for e in mine:
                eid, a = e["entity_id"], (states.get(e["entity_id"]) or {}).get("attributes") or {}
                if a.get("battery_type"):                    # інтеграція Battery Notes знає, які батарейки в пристрої
                    n = a.get("battery_quantity")
                    kind = kind or _clip(f"{n}×{a['battery_type']}" if isinstance(n, int) and n > 1 else a["battery_type"], 20)
                if a.get("device_class", e.get("original_device_class")) != "battery" or e.get("platform") == "mobile_app":
                    continue
                # Батарея самого пристрою — діагностична сутність; заряд авто чи домашнього накопичувача — ні.
                if eid.startswith("sensor.") and e.get("entity_category") == "diagnostic" and e.get("platform") != "battery_notes":
                    level = level or eid
                elif eid.startswith("binary_sensor."):
                    low = low or eid
            if any((states.get(e["entity_id"]) or {}).get("attributes", {}).get("device_class") == "battery" and e["entity_id"].startswith("sensor.") and not e.get("entity_category") for e in mine):
                level = low = None                           # заряд — головний показник пристрою: авто, накопичувач, телефон, а не батарейка в датчику
            if ieee is None and level is None and low is None:
                continue
            name = d.get("name_by_user") or d.get("name") or "?"
            out[d["id"]] = {"name": _clip(name), "area": _clip(rooms.get(d.get("area_id")), 40), "ieee": ieee, "level": level, "low": low, "kind": kind or "",
                            "ents": [e["entity_id"] for e in mine if e["entity_id"] in states]}
            if ieee:
                names[str(d.get("name") or "")] = ieee
        self._devices, self._names = out, names

    def _statistics(self, now: float) -> None:
        ids = [d["level"] for d in self._devices.values() if d["level"]]
        start = datetime.datetime.fromtimestamp(now - HISTORY * 86400, datetime.timezone.utc).isoformat()
        got = ht._ws({"type": "recorder/statistics_during_period", "start_time": start, "statistic_ids": ids, "period": "day", "types": ["mean"]})[0] if ids else {}
        self._fc = {}
        self._has_stats = bool(got) or not ids
        for eid, rows in (got or {}).items():
            days = [(r["start"] / 86400000, float(r["mean"])) for r in rows if r.get("mean") is not None]
            if days:
                self._fc[eid] = forecast(days, now / 86400)

    def tick(self) -> dict:
        if not ht.link.configured():
            self.error, self._at = "", None
            return {}
        now = self._now()
        ops = getattr(self.facade, "ops", None)
        if ops is not None and ops.settling():           # Home Assistant саме перезапускається: усе недоступне ненадовго
            return {}
        try:
            conf = ht._api("GET", "/api/config")
            if not isinstance(conf, dict) or conf.get("state") != "RUNNING":
                return {}
            states = {s["entity_id"]: s for s in ht._states()}
            if now - self._reg_at >= SLOW:
                self._registry(states)
                self._reg_at = now
            if now - self._stat_at >= DAILY or any(d["level"] and d["level"] not in self._fc for d in self._devices.values()) and now - self._stat_at >= DAILY / 4:
                try:
                    self._statistics(now)
                    self._stat_at = now
                except ht.HaToolError as e:              # рівні й мовчання видно й без історії
                    self._stat_at = now - DAILY + RETRY
                    self._has_stats = bool(self._fc)
                    self.log.info("здоров'я пристроїв: статистики немає: %r", e)
        except ht.HaToolError as e:
            self.error = str(e)
            return {"error": 1}
        self.error = ""
        with self._lock:
            self._look(states, now)
            self._at = now
            changed = self._judge()
            self._save()
        if changed:
            self.facade.run_engine_now("watchdog")
        return {"replace": sum(b["state"] == "now" for b in self._view["batteries"]), "soon": sum(b["state"] == "soon" for b in self._view["batteries"]),
                "silent": len(self._view["silent"]), "links": len(self._view["links"])}

    # ---- висновок ----
    def _look(self, states: dict, now: float) -> None:
        batteries, silent, links = [], [], []
        fresh = now - self._report_at < 3600             # звіти моста йдуть: лічильникам можна вірити
        today = int(now // 86400)
        for days in self._lqi.values():
            for k in [k for k in days if int(k) < today - LQI_KEEP]:
                del days[k]
        for key in [k for k in self._gone if k not in self._devices]:
            del self._gone[key]
        for did, d in self._devices.items():
            row = {"id": did, "name": d["name"], "area": d["area"]}
            alive = [s for s in (states.get(e) for e in d["ents"]) if s and s["state"] != "unavailable"]
            if alive or not d["ents"]:
                self._gone.pop(did, None)
            else:
                self._gone.setdefault(did, now)
            fc = self._fc.get(d["level"] or "") or {}
            powered = bool(d["level"] or d["low"])
            level = _pct((states.get(d["level"] or "") or {}).get("state"))
            if level is not None:
                self._level[did] = level
            known = self._level.get(did) if d["level"] else None
            low = (states.get(d["low"] or "") or {}).get("state") == "on"
            since = self._gone.get(did)
            heard = self._heard.get(d["ieee"] or "")
            if heard and fresh and (since is None or heard[0] < since):
                since = heard[0]
            quiet = since is not None and now - since >= (SILENT_BATTERY if powered else SILENT_MAINS)
            if powered and not fc.get("charged") and not (fc.get("dead") and not level):
                left = fc.get("days") if known is not None else None
                st = ("now" if low or known is not None and known <= EMPTY else "soon" if known is not None and known <= LOW or left is not None and left <= SOON_DAYS
                      else "later" if left is not None else "ok")
                batteries.append({**row, "level": None if known is None else round(known), "state": st, "days": left,
                                  "replaced": round(fc["replaced"] * 86400) if fc.get("replaced") else None, "type": self._types.get(did) or d["kind"]})
            if quiet:
                silent.append({**row, "since": round(since), "battery": powered, "level": None if known is None else round(known),
                               "flat": powered and (low or known is not None and known <= LOW)})
            elif d["ieee"]:
                q = self._link(d["ieee"], today)
                if q:
                    links.append({**row, **q})
        order = {"now": 0, "soon": 1, "later": 2, "ok": 3}
        batteries.sort(key=lambda b: (order[b["state"]], b["days"] if b["days"] is not None else 999, b["level"] if b["level"] is not None else 101, b["name"]))
        self._view = {"batteries": batteries, "silent": sorted(silent, key=lambda s: s["since"]), "links": sorted(links, key=lambda x: x["lqi"])}

    def _link(self, ieee: str, today: int) -> dict | None:
        """Слабка чи помітно ослабла ланка: середнє за тиждень проти попередніх чотирьох; замало даних — нічого."""
        def mean(rows):
            n = sum(r[1] for r in rows)
            return sum(r[0] for r in rows) / n if n else None
        days = {int(k): v for k, v in (self._lqi.get(ieee) or {}).items()}
        near, far = [v for k, v in days.items() if k > today - 7], [v for k, v in days.items() if today - 35 < k <= today - 7]
        q, was = mean(near), mean(far) if len(far) >= 7 else None
        if q is None or len(near) < 3 or sum(r[1] for r in near) < 20:
            return None
        worse = was is not None and q < LQI_DROP * was and q < 100
        return {"lqi": round(q), "before": None if was is None else round(was), "worse": worse} if q < LQI_WEAK or worse else None

    def _judge(self) -> bool:
        """Що каже вартовий: сіла батарейка й довге мовчання. «Скоро» й слабкі ланки — лише в картці. True — перелік змінився."""
        bad = {}
        for b in self._view["batteries"]:
            if b["state"] == "now" and b["id"] not in self._muted:
                bad["dev:bat:" + b["id"]] = f"Замініть батарейку: «{b['name']}»"
        flat = len(bad)
        for s in self._view["silent"]:
            if s["id"] not in self._muted and "dev:bat:" + s["id"] not in bad:
                bad["dev:quiet:" + s["id"]] = f"Пристрій давно мовчить: «{s['name']}»"
        out = {k: v for k, v in bad.items() if k.startswith("dev:bat:")} if flat <= MANY else {"dev:bat": f"Замініть батарейки, пристроїв: {flat}"}
        quiet = {k: v for k, v in bad.items() if k.startswith("dev:quiet:")}
        out.update(quiet if len(quiet) <= MANY else {"dev:quiet": f"Пристроїв, що давно мовчать: {len(quiet)}"})
        changed, self.confirmed = set(out) != set(self.confirmed), out
        return changed

    def _save(self) -> None:
        tmp = self._file.with_suffix(".tmp")
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"heard": self._heard, "gone": self._gone, "lqi": self._lqi, "types": self._types, "muted": self._muted, "level": self._level},
                                      ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._file)
        except OSError as e:
            self.log.warning("здоров'я пристроїв: стан не записано: %r", e)

    # ---- для вікна, огляду й агента ----
    def describe(self) -> dict:
        with self._lock:
            muted = set(self._muted)
            v = {k: [x for x in rows if x["id"] not in muted] for k, rows in self._view.items()}
            names = {d: r["name"] for d, r in self._devices.items()}
            buy: dict[str, dict] = {}
            for b in v["batteries"]:
                if b["state"] not in ("now", "soon"):
                    continue
                m = _QTY.match(b["type"])
                n, kind = (int(m[1]), m[2].strip()) if m else (1, b["type"])
                row = buy.setdefault(kind.casefold(), {"type": kind, "n": 0, "names": []})
                row["n"] += max(1, n)
                row["names"].append(b["name"])
            gaps = []
            if self.error:
                gaps.append({"title": self.error})
            elif self._at is not None and not self._has_stats and v["batteries"]:
                gaps.append({"title": "Home Assistant не має статистики розряду: прогнозу дати заміни немає, видно лише рівень."})
            return {**v, "at": self._at, "buy": sorted(buy.values(), key=lambda x: (not x["type"], x["type"].casefold())),
                    "muted": [{"id": k, "name": names.get(k) or _clip(m.get("name")), "at": m.get("at")} for k, m in self._muted.items()], "gaps": gaps}

    def rows(self) -> list[dict]:
        with self._lock:
            if self._at is None:
                return [{"id": "dev:state", "state": "unknown", "title": "Пристрої: ще не перевірено", "detail": ""}]
            out = [{"id": k, "state": "warn", "title": t, "detail": ""} for k, t in self.confirmed.items()]
            soon = sum(b["state"] == "soon" and b["id"] not in self._muted for b in self._view["batteries"])
            if not out:
                out.append({"id": "dev:state", "state": "ok", "title": "Пристрої на зв'язку, батарейки заряджені", "detail": f"замінити цього місяця: {soon}" if soon else ""})
            return out

    def set(self, device: str, actor: str, kind: str | None = None, muted: bool | None = None) -> dict:
        """Рішення людини: які батарейки в пристрої; не нагадувати про нього (пульт у шухляді, сезонний датчик)."""
        with self._lock:
            d = self._devices.get(device)
            if d is None and not (muted is False and device in self._muted):
                raise DeviceError("Такого пристрою немає.")
            name = d["name"] if d else str(self._muted[device].get("name") or "?")
            if kind is not None:
                kind = _clip(kind, 20).rstrip("…")
                if kind:
                    self._types[device] = kind
                else:
                    self._types.pop(device, None)
                for b in self._view["batteries"]:
                    if b["id"] == device:
                        b["type"] = kind or d["kind"]
                note = f"Пристрої: батарейки «{name}» — {kind or 'не вказано'}"
            elif muted is not None:
                if muted:
                    self._muted[device] = {"name": name, "at": round(self._now()), "by": actor}
                else:
                    self._muted.pop(device, None)
                note = f"Пристрої: про «{name}» більше не нагадувати" if muted else f"Пристрої: «{name}» знову під наглядом"
            else:
                raise DeviceError("Нічого міняти.")
            changed = self._judge()
            self._save()
        self.facade.journal.add(actor, "devices.set", True, note)
        if changed:
            self.facade.run_engine_now("watchdog")
        return self.describe()


def register(reg, dev: DeviceHealth) -> None:
    from .checks import Check

    def run(_wd, _mem, _auth):
        if dev._at is None:
            raise RuntimeError("пристрої ще не перевірено")      # порожній перелік вартовий прийняв би за «все минуло»
        return list(dev.confirmed.items())
    reg.register(Check("devices", "Батарейки й мовчазні пристрої", GROUP, ("dev:",), "Пристрої на зв'язку, батарейки заряджені", run,
                       "Сіла батарейка або пристрій, якого не чути кілька днів. Прогноз замін і слабкі ланки Zigbee — у картці на сторінці «Огляд».", rows=dev.rows))

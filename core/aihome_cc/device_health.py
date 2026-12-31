"""Здоров'я пристроїв із прогнозом (AH-208): батарейки з датою заміни, пристрої, що замовкли, ослаблі ланки Zigbee.

Лише читає. Навантаження на Zigbee2MQTT — жодного: усе береться з того, що він і так публікує.
  * рівні батарейок — чинні стани Home Assistant, нахил розряду — його ж добова статистика (раз на добу одним запитом);
  * «коли востаннє чули» датчик Zigbee — лічильник повідомлень у звіті `bridge/health` (раз на 10 хв, отримує radio.py):
    лічильник змінився — пристрій живий; час, коли звітів не було, мовчанням не вважається. Лампи й розетки можуть нічого не
    слати тижнями, тож про них, як і про датчики інших інтеграцій, судимо лише з того, що всі сутності недоступні;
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
DOUBT = 6 * 3600
EMPTY, LOW, SOON_DAYS, FAR_DAYS = 10, 20, 30, 120
HISTORY, WINDOW = 200, 60         # днів
REPLACED = 25                     # стрибок рівня вгору, який означає нову батарейку
CHARGED = 4                       # стільки стрибків за WINDOW — це акумулятор, який заряджають, а не батарейка
SILENT_BATTERY, SILENT_MAINS = 3 * 86400, 86400
LQI_KEEP, LQI_WEAK, LQI_DROP = 40, 40, 0.6
ORDER = {"now": 0, "soon": 1, "later": 2, "ok": 3}
BATCH = 50                        # стільки датчиків — один запит статистики
RECENT = 14                       # днів: розряд, що пришвидшився, видно на них, а не на WINDOW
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
    if days and days[-1][0] >= today - 7 and level is not None and level - statistics.median(x[1] for x in days[-3:]) >= REPLACED:
        return dict(out, replaced=today)          # щойно замінено: добова статистика цього ще не бачить
    if jumps:
        out["replaced"], days = days[jumps[-1]][0], days[jumps[-1]:]
    near = [x for x in days if x[0] >= today - WINDOW]
    if len(near) < 14 or near[-1][0] < today - 7:
        return out
    def fall(rows, apart, least):
        """Нахил, %/добу, або 0, коли розряд за ці дні непомітний."""
        slopes = [(b[1] - a[1]) / (b[0] - a[0]) for i, a in enumerate(rows) for b in rows[i + 1:] if b[0] - a[0] >= apart]
        slope = statistics.median(slopes) if slopes else 0.0
        drop = statistics.median(x[1] for x in rows[:3]) - statistics.median(x[1] for x in rows[-3:])
        return slope if drop >= least and slope <= -0.05 else 0.0
    last = statistics.median(x[1] for x in near[-3:])
    recent = [x for x in near if x[0] >= today - RECENT]
    drops = [a[1] - b[1] for a, b in zip(recent, recent[1:]) if a[1] - b[1] > 0.3]
    slope = fall(near, 7, 5)
    if len(drops) >= 3 and max(drops) <= sum(drops) / 2:      # наприкінці розряд пришвидшується; одна сходинка датчика — ще не розряд
        slope = min(slope, fall(recent, 4, 10))
    if not slope:
        return out                               # розряд непомітний: дати не вигадуємо
    left = ((last if level is None else level) - EMPTY) / -slope
    return dict(out, days=max(0, round(left))) if left <= FAR_DAYS else out


class DeviceHealth(Engine):
    name = "device_health"

    def __init__(self, facade, log, state: pathlib.Path = _STATE, now=time.time):
        super().__init__(facade, log, TICK)
        self._file, self._now = state, now
        self._lock = threading.RLock()
        raw = self._read()

        def part(key):
            return raw[key] if isinstance(raw.get(key), dict) else {}
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) < 1e12      # noqa: E731
        self._heard: dict[str, list] = {k: v for k, v in part("heard").items() if isinstance(v, list) and len(v) == 2 and num(v[0]) and (v[1] is None or num(v[1]))}      # ieee → [коли чули, лічильник]
        self._gone: dict[str, float] = {k: v for k, v in part("gone").items() if num(v)}      # пристрій → відколи недоступний увесь
        self._lqi: dict[str, dict[str, list]] = {k: {d: x for d, x in v.items() if isinstance(x, list) and len(x) == 2 and all(map(num, x)) and re.fullmatch(r"[0-9]{1,6}", d)}
                                                 for k, v in part("lqi").items() if isinstance(v, dict)}      # ieee → доба → [сума, скільки]
        self._types: dict[str, str] = {k: v for k, v in part("types").items() if isinstance(v, str)}
        self._muted: dict[str, dict] = {k: v for k, v in part("muted").items() if isinstance(v, dict)}
        self._level: dict[str, float] = {k: v for k, v in part("level").items() if num(v)}      # сутність → останній відомий рівень: замовклий пристрій його вже не каже
        self._low: dict[str, bool] = {k: v for k, v in part("low").items() if isinstance(v, bool)}      # те саме для датчика «батарейка сідає»
        self._quiet: dict[str, float] = {k: v for k, v in part("quiet").items() if num(v)}      # хто вже мовчить: без нових звітів «відновлено» не кажемо
        self._gap = 0.0                      # скільки міст мовчав, доки ми ще не знали реєстру
        self._report_at = raw["report"] if num(raw.get("report")) and raw["report"] <= now() + 600 else 0.0      # час останнього звіту моста
        self._up = raw["up"] if num(raw.get("up")) else 0.0      # скільки тоді працював міст
        self._total = raw["total"] if num(raw.get("total")) else 0
        self._period = 600.0
        self._doubt: dict[str, tuple] = {}        # сутність раптом показала значно менше: (яке повідомлення, коли)
        self._names: dict[str, str] = {}          # назва в Zigbee2MQTT → ieee
        self._devices: dict[str, dict] = {}
        self._reg_at = self._stat_at = 0.0
        self._days: dict[str, list] = {}          # сутність → добова статистика
        self._asked: set[str] = set()             # про кого статистику вже питали (дехто її не має)
        self.confirmed: dict[str, str] = {}
        self._view: dict = {"batteries": [], "silent": [], "links": []}
        self._at: float | None = None
        self.error = ""

    def _read(self) -> dict:
        """Збережений стан. Нечитний файл відкладаємо поруч (`.bad`): у ньому — рішення людини, і наступний запис їх стер би."""
        self._hold = False
        for again in range(5):
            try:
                raw = json.loads(self._file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
                break
            except FileNotFoundError:
                return {}
            except ValueError:
                break
            except OSError:
                if again == 4:
                    self._hold = True             # файл є, але зайнятий: цього запуску нічого в нього не пишемо
                    self.log.warning("здоров'я пристроїв: стан не прочитано, зміни цього запуску не збережуться")
                    return {}
                time.sleep(0.1)
        try:
            self._file.replace(self._file.with_suffix(".bad"))
        except OSError:
            self._hold = True
        self.log.warning("здоров'я пристроїв: файл стану пошкоджено, його відкладено")
        return {}

    def _fresh(self, now: float) -> bool:
        """Звіти моста йдуть: лічильникам можна вірити."""
        return now - self._report_at < max(3600, 2.5 * self._period)

    # ---- повідомлення Zigbee2MQTT: з потоку адаптера MQTT, через radio.py ----
    def on_health(self, report: dict, period: float = 600, reset: bool = False) -> None:
        at = float(report["response_time"]) / 1000
        devices = {k: int(d.get("messages") or 0) for k, d in (report.get("devices") or {}).items()}
        up, total = float((report.get("process") or {}).get("uptime_sec") or 0), sum(devices.values())
        with self._lock:
            self._period = period if 0 < period < 7 * 86400 else 600.0
            if at <= self._report_at or at > self._now() + 600:
                return
            gap = at - self._report_at if self._report_at else 0
            if gap > max(3600, 2.5 * self._period):      # звітів не було: стільки ж ніхто нікого й не чув
                for row in self._heard.values():
                    row[0] = min(at, row[0] + gap)
                self._gap += gap
                if self._devices:                        # одразу після старту реєстру ще немає: зсунемо, щойно він буде
                    self._shift()
            # Міст перезапустився або сам обнуляє лічильники після звіту: старе число ні про що не каже, будь-яке ненульове — новий голос.
            fresh = reset or up < self._up or total < self._total or bool(self._up and gap > up > 0)
            self._report_at, self._up, self._total = at, up, total
            for ieee in self._heard.keys() - devices.keys():      # після перезапуску міст пропускає тих, кого ще не чув: це нуль, а не старе число
                self._heard[ieee][1] = 0
            for ieee, n in devices.items():
                was = self._heard.get(ieee)
                if was is None:
                    self._heard[ieee] = [at, n]              # відлік мовчання — від першого звіту, який ми бачили
                elif n and (fresh or was[1] is None or n > was[1]):
                    self._heard[ieee] = [at, n]
                else:
                    was[1] = n

    def _shift(self) -> None:
        """Скільки міст мовчав, стільки недоступність його пристроїв нікому не рахується."""
        for did in self._gone:
            if did not in self._quiet and (self._devices.get(did) or {}).get("ieee"):
                self._gone[did] = min(self._report_at or self._now(), self._gone[did] + self._gap)
        self._gap = 0.0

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

    @staticmethod
    def _ask(*commands: dict) -> list:
        got = ht._ws(*commands)
        if any(x is None for x in got):              # відмова — не порожній перелік: старе лишається чинним
            raise ht.HaToolError("Home Assistant не віддав перелік пристроїв або статистику.")
        return got

    # ---- Home Assistant ----
    def _registry(self, states: dict) -> None:
        areas, devices, ents = self._ask({"type": "config/area_registry/list"}, {"type": "config/device_registry/list"}, {"type": "config/entity_registry/list"})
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
            level, low, kind = [], [], None
            for e in mine:
                eid, a = e["entity_id"], (states.get(e["entity_id"]) or {}).get("attributes") or {}
                if a.get("battery_type"):                    # інтеграція Battery Notes знає, які батарейки в пристрої
                    n = a.get("battery_quantity")
                    kind = kind or _clip(f"{n}×{a['battery_type']}" if isinstance(n, int) and n > 1 else a["battery_type"], 20)
                if a.get("device_class", e.get("original_device_class")) != "battery" or e.get("platform") == "mobile_app":
                    continue
                # Батарея самого пристрою — діагностична сутність; заряд авто чи домашнього накопичувача — ні.
                if eid.startswith("sensor.") and e.get("entity_category") == "diagnostic" and e.get("platform") != "battery_notes":
                    level.append(eid)
                elif eid.startswith("binary_sensor.") and e.get("platform") != "battery_notes":
                    low.append(eid)
            if any((states.get(e["entity_id"]) or {}).get("attributes", {}).get("device_class") == "battery" and e["entity_id"].startswith("sensor.") and not e.get("entity_category") for e in mine):
                level, low = [], []                          # заряд — головний показник пристрою: авто, накопичувач, телефон, а не батарейка в датчику
            if ieee is None and not level and not low:
                continue
            home = {"mqtt"} if ieee else {e.get("platform") for e in mine if e["entity_id"] in level + low}      # сутності інших інтеграцій на тому ж пристрої живі й тоді, коли його немає
            name = d.get("name_by_user") or d.get("name") or "?"
            out[d["id"]] = {"name": _clip(name), "area": _clip(rooms.get(d.get("area_id")), 40), "ieee": ieee, "level": level, "low": low, "kind": kind or "",
                            "ents": [e["entity_id"] for e in mine if e["entity_id"] in states and e.get("platform") in home]}
            if ieee:
                names[str(d.get("name") or "")] = ieee
        with self._lock:
            self._devices, self._names = out, names
            if out:                                          # пристроїв, яких уже немає, не пам'ятаємо; рішення людини (тип, «не стежити») — пам'ятаємо
                alive, ents_ = {d["ieee"] for d in out.values()}, {e for d in out.values() for e in d["level"] + d["low"]}
                for store, keep in ((self._lqi, alive), (self._heard, alive), (self._gone, out), (self._quiet, out), (self._level, ents_), (self._low, ents_)):
                    for k in [k for k in store if k not in keep]:
                        del store[k]

    def _statistics(self, now: float) -> None:
        ids = [e for d in self._devices.values() for e in d["level"]]
        start = datetime.datetime.fromtimestamp(now - HISTORY * 86400, datetime.timezone.utc).isoformat()
        out: dict[str, list] = {}
        for i in range(0, len(ids), BATCH):
            got = self._ask({"type": "recorder/statistics_during_period", "start_time": start, "statistic_ids": ids[i:i + BATCH], "period": "day", "types": ["mean"]})[0]
            for eid, rows in (got or {}).items():
                days = [(r["start"] / 86400000, float(r["mean"])) for r in rows if r.get("mean") is not None]
                if days:
                    out[eid] = days
        self._days, self._asked = out, set(ids)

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
            if now - self._stat_at >= DAILY or any(e not in self._asked for d in self._devices.values() for e in d["level"]) and now - self._stat_at >= DAILY / 4:
                try:
                    self._statistics(now)
                    self._stat_at = now
                except ht.HaToolError as e:              # рівні й мовчання видно й без історії
                    self._stat_at = now - DAILY + RETRY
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
        fresh = self._fresh(now)
        if self._gap and self._devices:
            self._shift()
        today = int(now // 86400)
        for days in self._lqi.values():
            for k in [k for k in days if int(k) < today - LQI_KEEP]:
                del days[k]
        if fresh:                                        # датчик, про якого міст мовчить від свого старту: відлік — звідси
            for d in self._devices.values():
                if d["ieee"]:
                    self._heard.setdefault(d["ieee"], [self._report_at, None])
        for did, d in self._devices.items():
            row = {"id": did, "name": d["name"], "area": d["area"]}
            alive = [s for s in (states.get(e) for e in d["ents"]) if s and s["state"] != "unavailable"]
            blind = bool(d["ieee"]) and not fresh and self._report_at > 0      # міст зупинено: недоступне все, і винен не пристрій; звітів не було ніколи — судимо з доступності
            if alive or not d["ents"]:
                self._gone.pop(did, None)
            elif not blind:
                self._gone.setdefault(did, now)
            powered = bool(d["level"] or d["low"])
            low = False
            for e in d["low"]:                           # замовклий датчик рівня вже не каже — віримо останньому слову
                st = (states.get(e) or {}).get("state")
                if st in ("on", "off"):
                    self._low[e] = st == "on"
                low = low or self._low.get(e, False)
            charged = False
            cells = []                                   # батарейок у пристрої може бути кілька (замок і клавіатура): показуємо найгіршу
            for e in d["level"]:
                known, fc = self._reading(e, states.get(e) or {}), {}
                if e in self._days:
                    fc = forecast(self._days[e], now / 86400, known)
                charged = charged or bool(fc.get("charged"))
                if not fc.get("charged") and not (fc.get("dead") and not known):
                    left = fc.get("days") if known is not None else None
                    st = ("now" if known is not None and known <= EMPTY else "soon" if (left <= SOON_DAYS if left is not None else known is not None and known <= LOW)
                          else "later" if left is not None else "ok")
                    cells.append((ORDER[st], known if known is not None else 101, st, known, left, fc.get("replaced")))
            _, _, state, known, left, changed_at = min(cells, key=lambda c: c[:2], default=(0, 0, "ok", None, None, None))
            heard = self._heard.get(d["ieee"] or "")
            since = self._gone.get(did)
            if powered and heard and fresh and (since is None or heard[0] < since):
                since = heard[0]
            quiet = since is not None and now - since >= (SILENT_BATTERY if powered else SILENT_MAINS)
            if blind:                                    # перевірити нема чим: хто мовчав, той і мовчить, а нових винних немає
                quiet, since = did in self._quiet, self._quiet.get(did)
            if quiet:
                self._quiet[did] = since
            else:
                self._quiet.pop(did, None)
            if cells or d["low"] and not charged:     # лише акумулятори — не батарейки, що б не казав їхній датчик «сідає»
                st = "now" if low else state
                batteries.append({**row, "level": None if known is None else round(known), "state": st, "days": left,
                                  "replaced": round(changed_at * 86400) if changed_at else None, "type": self._types.get(did) or d["kind"]})
            if quiet:
                silent.append({**row, "since": round(since), "battery": powered, "level": None if known is None else round(known),
                               "flat": powered and (low or known is not None and known <= LOW)})
            elif d["ieee"]:
                q = self._link(d["ieee"], today)
                if q:
                    links.append({**row, **q})
        batteries.sort(key=lambda b: (ORDER[b["state"]], b["days"] if b["days"] is not None else 999, b["level"] if b["level"] is not None else 101, b["name"]))
        self._view = {"batteries": batteries, "silent": sorted(silent, key=lambda s: s["since"]), "links": sorted(links, key=lambda x: x["lqi"])}

    def _reading(self, eid: str, st: dict) -> float | None:
        """Рівень, якому віримо: останній відомий, якщо зараз його немає; раптовий провал — коли датчик підтвердив його
        новим повідомленням або не змінив думки кілька годин."""
        was, level = self._level.get(eid), _pct(st.get("state"))
        stamp, now = str(st.get("last_reported") or st.get("last_updated") or ""), self._now()
        if level is None:
            return was
        if was is not None and was - level > REPLACED:
            first = self._doubt.setdefault(eid, (stamp, now))
            if first[0] == stamp and now - first[1] < DOUBT:
                return was
        self._doubt.pop(eid, None)
        self._level[eid] = level
        return level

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
        for s in self._view["silent"]:
            if s["id"] not in self._muted and "dev:bat:" + s["id"] not in bad:
                bad["dev:quiet:" + s["id"]] = f"Пристрій давно мовчить: «{s['name']}»"
        changed, self.confirmed = set(bad) != set(self.confirmed), bad
        return changed

    def _save(self) -> None:
        if self._hold:
            return
        tmp = self._file.with_suffix(".tmp")
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"heard": self._heard, "gone": self._gone, "lqi": self._lqi, "types": self._types, "muted": self._muted, "level": self._level,
                                       "low": self._low, "quiet": self._quiet, "report": self._report_at, "up": self._up, "total": self._total},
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
            if self._blind():
                gaps.append({"title": "Zigbee2MQTT не надсилає звітів: чи не замовк котрийсь датчик Zigbee, видно лише з доступності в Home Assistant."
                             if not self._report_at else "Zigbee2MQTT не надсилає звітів: чи не замовк котрийсь датчик Zigbee, зараз не видно."})
            if not self.error and self._at is not None and not self._days and v["batteries"]:
                gaps.append({"title": "Home Assistant не має статистики розряду: прогнозу дати заміни немає, видно лише рівень."})
            return {**v, "at": self._at, "buy": sorted(buy.values(), key=lambda x: (not x["type"], x["type"].casefold())),
                    "muted": [{"id": k, "name": names.get(k) or _clip(m.get("name")), "at": m.get("at")} for k, m in self._muted.items()], "gaps": gaps}

    def _blind(self) -> bool:
        return self._at is not None and any(d["ieee"] for d in self._devices.values()) and not self._fresh(self._now())

    def rows(self) -> list[dict]:
        with self._lock:
            if self._at is None:
                return [{"id": "dev:state", "state": "unknown", "title": "Пристрої: ще не перевірено", "detail": ""}]
            out = [{"id": k, "state": "warn", "title": t, "detail": ""} for k, t in self.confirmed.items()]
            soon = sum(b["state"] == "soon" and b["id"] not in self._muted for b in self._view["batteries"])
            if not out and self._report_at and self._blind():
                out.append({"id": "dev:state", "state": "unknown", "title": "Датчики Zigbee: зв'язок не перевіряється", "detail": "Zigbee2MQTT не надсилає звітів"})
            elif not out:
                out.append({"id": "dev:state", "state": "ok", "title": "Батарейки заряджені, датчики на зв'язку", "detail": f"замінити цього місяця: {soon}" if soon else ""})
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
    reg.register(Check("devices", "Батарейки й мовчазні пристрої", GROUP, ("dev:",), "Батарейки заряджені, датчики на зв'язку", run,
                       "Сіла батарейка або датчик, якого не чути кілька днів. Прогноз замін і слабкі ланки Zigbee — у картці на сторінці «Огляд».", rows=dev.rows))

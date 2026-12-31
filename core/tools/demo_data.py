"""Сторінка «Дані» в демо (AH-299): вигадана модель будинку, дев'ять днів подій і заступник колектора.

Модель складено з того самого вигаданого дому (demo_home.py), тож кожна її сутність там справді є. Події вигадані, але
складаються в поведінку: рух у передпокої — за кілька секунд світло, перед сном гасне люстра й закриваються жалюзі. Тож
зрізи, теплова карта й «що йде одне за одним» рахує справжнє ядро, як на справжній базі.

Замість процесу колектора — двигун у пам'яті ядра: пауза й налаштування діють, раз на кілька секунд у базу йде запис.
"""
from __future__ import annotations
import asyncio
import datetime
import gzip
import json
import pathlib
import random
import shutil
import time
import types

HOUSE = "demo-house"
DAYS = 9
FLOORS = [("ground", "Перший поверх", "Ground floor", 0, ("hall", "kitchen", "living", "bath")), ("upper", "Другий поверх", "Upper floor", 1, ("bedroom", "kids")),
          ("outside", "Надворі", "Outside", None, ("garage", "yard"))]
WHOLE = "home"                                       # зона того, що не належить жодній кімнаті: лічильник, інвертор, мешканці
ROLES = {"light": "lights", "switch": "switches", "climate": "climate", "cover": "covers", "media_player": "media", "person": "people"}
CLASSES = {"motion": "presence_motion", "door": "openings", "moisture": "safety_sensors", "temperature": "environment", "humidity": "environment",
           "battery": "battery", "power": "energy", "energy": "energy"}
NEW = "sensor.yard_humidity"                         # у домі є, у моделі ще ні: «Звірити» має що знайти
GENERATOR = '''"""Генератор моделі демо: справжній читає реєстри Home Assistant, цей віддає готове."""
import pathlib, shutil, sys
root = pathlib.Path(__file__).resolve().parents[1]
for out in [root / "_generated" / "areas"] + ([root / "structure" / "areas"] if "--write" in sys.argv else []):
    shutil.copytree(root / "tools" / "areas", out, dirs_exist_ok=True)
'''


def role_of(entity_id: str, device_class: str | None) -> str | None:
    return ROLES.get(entity_id.split(".")[0]) or CLASSES.get(device_class or "")


def areas_of(home) -> dict[str, dict]:
    """Зони моделі: area_id → вміст файла зони."""
    t = home.t
    from demo_home import AREAS
    names = {k: t(uk, en) for k, uk, en in AREAS}
    names[WHOLE] = t("Увесь дім", "Whole home")
    out = {k: {"area_id": k, "name": n, "kind": "virtual" if k == WHOLE else "outdoor" if k == "yard" else "room",
               "risk": {"area_level": "elevated" if k in ("bath", "garage") else "normal"}, "devices": [], "entities": {}, "automations": []} for k, n in names.items()}
    devices = {d["id"]: d for d in home.devices}
    for e in home.entities:
        a = home.states[e["entity_id"]]["attributes"]
        role, dev = role_of(e["entity_id"], a.get("device_class")), devices.get(e["device_id"])
        if role is None:
            continue
        area = out[e["area_id"] or WHOLE]
        if dev and dev["name"] not in [d["name"] for d in area["devices"]]:
            area["devices"].append({"name": dev["name"], "manufacturer": dev["manufacturer"], "model": dev["model"]})
        area["entities"].setdefault(role, []).append({"entity_id": e["entity_id"], "name": a["friendly_name"], "device_class": a.get("device_class"), "device": dev["name"] if dev else ""})
    night = home.states["automation.night_mode"]["attributes"]
    out["living"]["automations"].append({"id": "night_mode", "alias": night["friendly_name"], "entities_here": ["light.living_ceiling_light", "cover.living_blinds"]})
    return out


def day_events(start: float) -> list[tuple[float, str, str, str]]:
    """Вигадана доба від місцевої півночі start: (час, сутність, було, стало). Та сама доба — ті самі події."""
    rnd = random.Random(int(start))
    out: list[tuple[float, str, str, str]] = []

    def blink(at: float, eid: str, seconds: float) -> None:
        out.extend([(at, eid, "off", "on"), (at + seconds, eid, "on", "off")])
    hours = [6.8, 7.3, 7.9, 8.4, 12.6, 13.1, 15.2, 17.6, 18.1, 18.7, 19.3, 20.2, 21.1, 22.4]
    if datetime.datetime.fromtimestamp(start).weekday() >= 5:      # у вихідні встають пізніше, а вдома — цілий день
        hours = [h + 1.6 if h < 9 else h for h in hours] + [10.8, 11.6, 14.3, 16.4]
    for h in hours:
        at = start + h * 3600 + rnd.uniform(-900, 900)
        dark = not 8.5 < h < 16.5
        if h in (7.9, 8.4, 17.6, 18.1) or rnd.random() < 0.2:      # хтось пішов чи прийшов
            blink(at - rnd.uniform(3, 7), "binary_sensor.hall_front_door", rnd.uniform(4, 15))
        blink(at, "binary_sensor.hall_motion", rnd.uniform(40, 120))
        if dark:
            blink(at + rnd.uniform(1, 4), "light.hall_light", rnd.uniform(150, 400))
        at += rnd.uniform(200, 900)
        blink(at, "binary_sensor.kitchen_motion", rnd.uniform(60, 500))
        if dark:
            blink(at + rnd.uniform(1, 5), "light.kitchen_table_light", rnd.uniform(900, 2400))
        if rnd.random() < 0.5:
            blink(at + rnd.uniform(25, 70), "switch.kitchen_kettle", rnd.uniform(150, 240))
        if rnd.random() < 0.6:
            blink(at + rnd.uniform(300, 1500), "binary_sensor.bath_motion", rnd.uniform(60, 400))
    evening, bed = start + 17.2 * 3600 + rnd.uniform(-600, 600), start + 23.2 * 3600 + rnd.uniform(-900, 900)
    out += [(evening, "light.living_ceiling_light", "off", "on"), (bed, "light.living_ceiling_light", "on", "off"),
            (bed + rnd.uniform(2, 6), "cover.living_blinds", "open", "closed"), (start + 7.6 * 3600 + rnd.uniform(-900, 900), "cover.living_blinds", "closed", "open"),
            (start + 19 * 3600, "media_player.living_tv", "off", "playing"), (bed - 300, "media_player.living_tv", "playing", "off")]
    for eid, base, wave, every in [("sensor.living_temperature", 21.4, .7, 2400), ("sensor.kitchen_temperature", 22.1, 1.1, 1800), ("sensor.bedroom_temperature", 19.7, .6, 3600),
                                   ("sensor.bath_humidity", 48, 9, 2700), ("sensor.yard_temperature", -3, 2.5, 3600), ("sensor.power_now", 1300, 700, 600)]:
        at, was = start + rnd.uniform(0, every), None
        while at < start + 86400:
            day = max(0.0, 1 - abs((at - start) / 3600 - 16) / 9)      # тепліше й більше споживання — під вечір
            now = str(round(base + wave * day + rnd.uniform(-wave, wave) / 3, 0 if base > 100 else 1))
            if now != was:
                out.append((at, eid, was or now, now))
            at, was = at + every * rnd.uniform(.7, 1.3), now
    return sorted(out)


def record(meta: dict, at: float, eid: str, was: str, now: str, reason: str = "change") -> dict:
    return {"ts": datetime.datetime.fromtimestamp(at, datetime.timezone.utc).isoformat(timespec="seconds"), "eid": eid, "old": was, "new": now,
            "domain": eid.split(".")[0], "reason": reason, "src": "ws", **meta.get(eid, {"role": None, "zone": None, "floor": None})}


def places(areas: dict[str, dict]) -> dict[str, dict]:
    floor = {a: f for f, _uk, _en, _level, ids in FLOORS for a in ids}
    return {x["entity_id"]: {"role": role, "zone": aid, "floor": floor.get(aid)} for aid, a in areas.items() for role, rows in a["entities"].items() for x in rows}


def day_file(store: pathlib.Path, at: float) -> pathlib.Path:
    return store / f"events-{datetime.datetime.fromtimestamp(at, datetime.timezone.utc):%Y-%m-%d}.jsonl"


def seed(data: pathlib.Path, lang: str = "uk", now: float | None = None) -> None:
    """Тека дому демо: house-model і behavior\\store. Попередню, від минулого запуску в цій самій теці, замінює."""
    import yaml
    from demo_home import Home
    now = time.time() if now is None else now
    house, home = data / HOUSE, Home(lang)
    shutil.rmtree(house, ignore_errors=True)
    model, store = house / "house-model", house / "behavior" / "store"
    areas = areas_of(home)

    def put(path: pathlib.Path, body) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body if isinstance(body, str) else yaml.safe_dump(body, allow_unicode=True, sort_keys=False), encoding="utf-8")
    for aid, a in areas.items():
        put(model / "tools" / "areas" / f"{aid}.yaml", a)
        old = {**a, "entities": {r: [x for x in rows if x["entity_id"] != NEW] for r, rows in a["entities"].items()}}
        put(model / "structure" / "areas" / f"{aid}.yaml", old)
    put(model / "structure" / "index.yaml", {"floors": [{"floor_id": f, "name": home.t(uk, en), "level": level, "areas": list(ids)} for f, uk, en, level, ids in FLOORS]})
    put(model / "tools" / "generate_structure.py", GENERATOR)
    put(house / "behavior" / "collector.py", "# The demo has no collector of its own: core/tools/demo_data.py stands in for it.\n")
    meta, today = places(areas), datetime.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    days: dict[pathlib.Path, list[str]] = {}
    for back in range(DAYS, -1, -1):
        for ev in day_events((today - datetime.timedelta(days=back)).timestamp()):
            if ev[0] <= now:
                days.setdefault(day_file(store, ev[0]), []).append(json.dumps(record(meta, *ev), ensure_ascii=False) + "\n")
    store.mkdir(parents=True, exist_ok=True)
    for path, lines in days.items():
        if path == day_file(store, now):              # нинішня доба ще пишеться, минулі — стиснені, як у справжній базі
            path.write_text("".join(lines), encoding="utf-8")
        else:
            with gzip.open(f"{path}.gz", "wt", encoding="utf-8") as f:
                f.writelines(lines)


EVERY = 5                                            # с між записами заступника колектора


def settings_module() -> types.SimpleNamespace:
    """Сталі, які справжній collector.py тримає в модулі: їх показує й міняє сторінка."""
    return types.SimpleNamespace(IN_ROLES={"lights", "switches", "covers", "climate", "media", "openings", "presence_motion", "safety_sensors", "environment", "energy", "people"},
                                 EXTRA_STATE_DOMAINS={"alarm_control_panel", "input_boolean"}, RETENTION_DAYS=365, STORE_CAP_GB=20, FREE_FLOOR_GB=20, HEARTBEAT_SEC=900, FLUSH_SEC=EVERY,
                                 BACKFILL_MAX_SEC=12 * 3600, ENERGY={"sensor.power_now": 25, "sensor.solar_power": 25, "sensor.energy_today": 0.1},
                                 BANDS={"temperature": 0.2, "humidity": 2.0, "battery": 5.0})


def install(data: pathlib.Path) -> None:
    """У процесі демо-ядра, до завантаження решти: заступник колектора, а експорт бази — у теку демо, не в «Завантаження»."""
    from aihome_cc import data as page
    from aihome_cc.engines import collector_client
    from aihome_cc.engines.collector_engine import CollectorEngine
    page.EXPORT_DIR = data / "demo-exports"

    class DemoCollector(CollectorEngine):
        def __init__(self, facade, log):
            super().__init__(facade, log)
            self._meta = places(page.read_areas(page.MODEL_DIR / "structure" / "areas"))
            self._born = time.time()
            self._told = {"events_in": 0, "written": 0, "skip_scope": 0, "skip_band": 0, "skip_dup": 0}

        def _load(self):
            if self._C is None:
                self._C = settings_module()
            return self._C

        def set_pause(self, on: bool, by: str = "") -> None:
            super().set_pause(on, by)
            self._publish()

        def reload_semantics(self) -> int:
            self._meta = places(page.read_areas(page.MODEL_DIR / "structure" / "areas"))
            return len(self._meta)

        def restart(self) -> str:
            return "Колектор перезапускається. Пропущене за цей час він дочитає з історії Home Assistant."

        def _publish(self) -> None:
            n = self._told
            self.facade.update_engine(self.name, {"health": "paused" if self._pause else "ok", "last_error": None, "telemetry": {
                **n, "in_per_sec": 0 if self._pause else round(22 / EVERY, 1), "skips": {"domain": n["skip_scope"] * 6 // 10, "numeric": n["skip_scope"] * 3 // 10, "noise": n["skip_scope"] // 10},
                "live": not self._pause, "paused": bool(self._pause), "disk_paused": False, "buffer": 0, "gaps": 0, "backfilled": 0, "started": self._born, "crashes": 0}})

        async def run(self, stop: asyncio.Event) -> None:
            self.module()
            saved = self.saved_settings()
            if saved:
                self.apply_settings(saved, save=False)
            was, store = "1840", page.BEHAVIOR_DIR / "store"
            while not stop.is_set():
                if not self._pause:
                    now, at = str(1840 + round(random.uniform(-160, 160))), time.time()
                    if "energy" in self._C.IN_ROLES:
                        with open(day_file(store, at), "a", encoding="utf-8") as f:
                            f.write(json.dumps(record(self._meta, at, "sensor.power_now", was, now)) + "\n")
                        self._told["written"] += 1
                    was = now
                    for key, n in (("events_in", 22), ("skip_scope", 14), ("skip_band", 5), ("skip_dup", 2)):
                        self._told[key] += n
                self._publish()
                try:
                    await asyncio.wait_for(stop.wait(), timeout=EVERY)
                except asyncio.TimeoutError:
                    pass
    collector_client.CollectorClient = DemoCollector

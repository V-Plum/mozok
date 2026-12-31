"""Вигаданий дім для демо-режиму (AH-271): заступник Home Assistant.

Відповідає на ті запити, якими ядро Mozok читає справжній Home Assistant (REST і WebSocket), але віддає
вигаданий будинок: кімнати, пристрої, оновлення, інтеграції, доповнення. Нічого справжнього тут немає й бути
не може — жодних імен, адрес чи назв із чийогось дому. Зміни (оновити, перезапустити, викликати службу)
приймає і чесно «виконує» у власній пам'яті: оновлене зникає з переліку, перезапуск триває кілька секунд.

Запускається з demo.py; окремо: python demo_home.py --port 8798 [--lang en].
"""
from __future__ import annotations
import argparse
import asyncio
import datetime
import itertools
import json
import math
import re
import time

from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route, WebSocketRoute

TOKEN = "demo-token-not-a-secret"
VERSION, NEXT = "2026.12.4", "2027.1.0"

# (ключ, назва українською, назва англійською)
AREAS = [("living", "Вітальня", "Living room"), ("kitchen", "Кухня", "Kitchen"), ("bedroom", "Спальня", "Bedroom"),
         ("kids", "Дитяча", "Kids' room"), ("bath", "Ванна", "Bathroom"), ("hall", "Передпокій", "Hallway"),
         ("garage", "Гараж", "Garage"), ("yard", "Подвір'я", "Yard")]


def _now(delta: float = 0) -> str:
    return datetime.datetime.fromtimestamp(time.time() + delta, datetime.timezone.utc).isoformat()


_LATIN = dict(zip("абвгґдеєжзиіїйклмнопрстуфхцчшщьюя", "a b v g g d e ie zh z i i i i k l m n o p r s t u f kh ts ch sh shch  iu ia".split(" ")))


def _slug(name: str) -> str:
    """Приблизно так Home Assistant робить з назви entity_id."""
    return re.sub(r"[^a-z0-9]+", "_", "".join(_LATIN.get(c, c) for c in name.lower())).strip("_")


class Home:
    """Стан вигаданого дому."""

    def __init__(self, lang: str = "uk"):
        self.en = lang == "en"
        self.started = time.time()
        self.down_until = 0.0
        self.states: dict[str, dict] = {}
        self.entities: list[dict] = []
        self.devices: list[dict] = []
        self.issues: list[dict] = []
        self.calls: list[dict] = []
        self.reloaded: set[str] = set()              # інтеграції, які після перезавантаження ожили
        self._build()
        self.automations = self._automations()

    def t(self, uk: str, en: str) -> str:
        return en if self.en else uk

    def area(self, key: str) -> str:
        return next(self.t(u, e) for k, u, e in AREAS if k == key)

    def _automations(self) -> dict[str, dict]:
        """Тексти автоматизацій: id → те, що віддає /api/config/automation/config/<id>."""
        def one(key: str, triggers: list, actions: list) -> dict:
            return {"id": key, "alias": self.states[f"automation.{key}"]["attributes"]["friendly_name"], "description": "", "triggers": triggers, "conditions": [], "actions": actions, "mode": "single"}

        def on(service: str, eid: str, **data) -> dict:
            return {"action": service, "target": {"entity_id": eid}, **({"data": data} if data else {})}
        said = self.t("Протікання у ванній", "A leak in the bathroom")
        rows = [one("evening_lights", [{"trigger": "sun", "event": "sunset"}], [on("light.turn_on", "light.living_ceiling_light", brightness_pct=70)]),
                one("away_heating", [{"trigger": "state", "entity_id": ["person.resident_a", "person.resident_b"], "to": "not_home", "for": "00:30:00"}], [on("climate.set_temperature", "climate.living", temperature=18)]),
                one("leak_alarm", [{"trigger": "state", "entity_id": "binary_sensor.bath_leak", "to": "on"}], [on("switch.turn_off", "switch.yard_pump"), {"action": "notify.persistent_notification", "data": {"message": said}}]),
                one("night_mode", [{"trigger": "time", "at": "23:30:00"}], [on("light.turn_off", "light.living_ceiling_light"), on("cover.close_cover", "cover.living_blinds")]),
                one("garden_watering", [{"trigger": "time", "at": "06:00:00"}], [on("switch.turn_on", "switch.yard_pump"), {"delay": "00:20:00"}, on("switch.turn_off", "switch.yard_pump")])]
        return {r["id"]: r for r in rows}

    def automation_state(self, key: str) -> dict | None:
        return next((s for e, s in self.states.items() if e.startswith("automation.") and s["attributes"].get("id") == key), None)

    def save_automation(self, key: str, cfg: dict) -> None:
        self.calls.append({"t": time.time(), "automation": key})
        self.automations[key] = {**cfg, "id": key}
        name, s = str(cfg.get("alias") or key), self.automation_state(key)
        if s:
            s["attributes"]["friendly_name"], s["last_updated"] = name, _now()
        else:                                        # як у Home Assistant: сутність зветься за назвою, а id лишається в атрибуті
            slug = _slug(name) or key
            eid = next(e for e in (f"automation.{slug}" + (f"_{n}" if n > 1 else "") for n in itertools.count(1)) if e not in self.states)
            self.add(eid, "on", name, last_triggered=None, mode=cfg.get("mode", "single"), id=key, ago=0)

    def drop_automation(self, key: str) -> bool:
        self.calls.append({"t": time.time(), "automation_removed": key})
        s = self.automation_state(key)
        if s:
            self.states.pop(s["entity_id"])
            self.entities = [e for e in self.entities if e["entity_id"] != s["entity_id"]]
        return self.automations.pop(key, None) is not None

    def runs(self, key: str) -> list[dict]:
        """Прогони автоматизації: один, у мить її last_triggered."""
        s, cfg = self.automation_state(key), self.automations.get(key)
        at = s and s["attributes"].get("last_triggered")
        if not at or not cfg:
            return []

        def rows(*names) -> list:                    # HA приймає і один об'єкт замість переліку, і старі назви полів
            v = next((cfg[n] for n in names if cfg.get(n)), [])
            return v if isinstance(v, list) else [v]
        steps = ["trigger/0", *[f"action/{i}" for i in range(len(rows("actions", "action")))]]
        first = next(iter(rows("triggers", "trigger")), None)
        return [{"run_id": f"demo-{key}", "domain": "automation", "item_id": key, "state": "stopped", "script_execution": "finished", "last_step": steps[-1], "error": None,
                 "trigger": str(first.get("trigger") or first.get("platform") or "") if isinstance(first, dict) else "", "timestamp": {"start": at, "finish": at},
                 "trace": {p: [{"path": p, "timestamp": at, "result": {}}] for p in steps}, "config": cfg}]

    def add(self, entity_id: str, state: str, name: str, area: str | None = None, device: str | None = None, ago: float = 600, **attrs) -> None:
        self.states[entity_id] = {"entity_id": entity_id, "state": state, "attributes": {"friendly_name": name, **attrs},
                                  "last_changed": _now(-ago), "last_updated": _now(-ago), "last_reported": _now(-ago),
                                  "context": {"id": "demo", "parent_id": None, "user_id": None}}
        dev = None
        if device:
            dev = "dev_" + device.lower().replace(" ", "_")
            if not any(d["id"] == dev for d in self.devices):
                self.devices.append({"id": dev, "name": device, "name_by_user": None, "area_id": area, "manufacturer": "Demo", "model": "Model D",
                                     "sw_version": "1.0", "disabled_by": None, "config_entries": ["entry_zigbee"], "identifiers": [["demo", dev]],
                                     "connections": [], "via_device_id": None, "entry_type": None, "labels": []})
        self.entities.append({"entity_id": entity_id, "name": None, "original_name": name, "area_id": area, "device_id": dev, "platform": "demo",
                              "disabled_by": None, "hidden_by": None, "entity_category": None, "unique_id": entity_id, "labels": [],
                              "config_entry_id": "entry_zigbee", "icon": None, "has_entity_name": False, "options": {}, "translation_key": None})

    def _build(self) -> None:
        t, a = self.t, self.area
        for key, uk, en, lit in [("living", "Люстра", "Ceiling light", True), ("living", "Торшер", "Floor lamp", False), ("kitchen", "Світло над столом", "Table light", True),
                                 ("kitchen", "Підсвітка стільниці", "Counter strip", True), ("bedroom", "Нічник", "Night light", False), ("kids", "Світло", "Light", False),
                                 ("bath", "Дзеркало", "Mirror light", False), ("hall", "Світло", "Light", False), ("garage", "Світло", "Light", False), ("yard", "Ліхтарі", "Lanterns", True)]:
            n = f"{a(key)}: {t(uk, en).lower()}"
            eid = f"light.{key}_{en.lower().replace(' ', '_')}"
            self.add(eid, "on" if lit else "off", n, key, n, brightness=180 if lit else None, supported_color_modes=["brightness"])
        temps = {"living": 21.6, "kitchen": 22.3, "bedroom": 19.8, "kids": 21.1, "bath": 23.4, "garage": 9.2, "yard": -3.5}
        for key, v in temps.items():
            dev = f"{a(key)}: {t('датчик клімату', 'climate sensor')}"
            self.add(f"sensor.{key}_temperature", str(v), f"{a(key)}: {t('температура', 'temperature')}", key, dev, device_class="temperature", unit_of_measurement="°C", state_class="measurement")
            self.add(f"sensor.{key}_humidity", str(round(38 + v % 7 * 3)), f"{a(key)}: {t('вологість', 'humidity')}", key, dev, device_class="humidity", unit_of_measurement="%", state_class="measurement")
            self.add(f"sensor.{key}_climate_battery", str(int(60 + v * 1.3) % 100), f"{a(key)}: {t('батарея датчика', 'sensor battery')}", key, dev, device_class="battery", unit_of_measurement="%")
            self.entities[-1]["entity_category"] = "diagnostic"
        self.states["sensor.garage_climate_battery"]["state"] = "7"
        for key in ("living", "kitchen", "hall", "bath"):
            dev = f"{a(key)}: {t('датчик руху', 'motion sensor')}"
            self.add(f"binary_sensor.{key}_motion", "on" if key == "kitchen" else "off", f"{a(key)}: {t('рух', 'motion')}", key, dev, device_class="motion", ago=40 if key == "kitchen" else 1500)
        for key, uk, en, st in [("hall", "Вхідні двері", "Front door", "off"), ("garage", "Ворота", "Garage door", "off"), ("kitchen", "Вікно", "Window", "on")]:
            self.add(f"binary_sensor.{key}_{en.lower().replace(' ', '_')}", st, f"{a(key)}: {t(uk, en).lower()}", key, f"{a(key)}: {t(uk, en).lower()}", device_class="door")
        self.add("binary_sensor.bath_leak", "off", f"{a('bath')}: {t('протікання', 'leak')}", "bath", f"{a('bath')}: {t('датчик протікання', 'leak sensor')}", device_class="moisture")
        self.add("binary_sensor.yard_gate_sensor", "unavailable", f"{a('yard')}: {t('хвіртка', 'gate')}", "yard", f"{a('yard')}: {t('датчик хвіртки', 'gate sensor')}", device_class="door", ago=5 * 3600)
        for key, tgt, cur, mode in [("living", 21.5, 21.6, "heat"), ("bedroom", 19.5, 19.8, "heat"), ("kids", 21.0, 21.1, "off")]:
            self.add(f"climate.{key}", mode, f"{a(key)}: {t('опалення', 'heating')}", key, f"{a(key)}: {t('термостат', 'thermostat')}", temperature=tgt, current_temperature=cur,
                     hvac_modes=["off", "heat"], min_temp=7, max_temp=30)
        self.add("switch.yard_pump", "off", f"{a('yard')}: {t('насос поливу', 'watering pump')}", "yard", f"{a('yard')}: {t('розетка насоса', 'pump socket')}")
        self.add("switch.kitchen_kettle", "off", f"{a('kitchen')}: {t('чайник', 'kettle')}", "kitchen", f"{a('kitchen')}: {t('розетка чайника', 'kettle socket')}")
        self.add("cover.living_blinds", "open", f"{a('living')}: {t('жалюзі', 'blinds')}", "living", f"{a('living')}: {t('жалюзі', 'blinds')}", current_position=100)
        self.add("media_player.living_tv", "off", f"{a('living')}: {t('телевізор', 'TV')}", "living", f"{a('living')}: {t('телевізор', 'TV')}")
        self.add("sensor.power_now", "1840", t("Споживання зараз", "Power now"), None, t("Лічильник на вводі", "Mains meter"), device_class="power", unit_of_measurement="W", state_class="measurement")
        self.add("sensor.energy_today", "14.7", t("Спожито сьогодні", "Energy today"), None, t("Лічильник на вводі", "Mains meter"), device_class="energy", unit_of_measurement="kWh", state_class="total_increasing")
        self.add("sensor.solar_power", "620", t("Сонячні панелі", "Solar panels"), None, t("Інвертор", "Inverter"), device_class="power", unit_of_measurement="W", state_class="measurement")
        self.add("sensor.battery_level", "76", t("Акумулятор дому", "Home battery"), None, t("Інвертор", "Inverter"), device_class="battery", unit_of_measurement="%")
        for who, uk, en, st in [("resident_a", "Мешканець А", "Resident A", "home"), ("resident_b", "Мешканець Б", "Resident B", "not_home")]:
            self.add(f"person.{who}", st, t(uk, en), ago=3 * 3600)
        self.add("sun.sun", "below_horizon", t("Сонце", "Sun"))
        self.add("weather.home", "snowy", t("Погода", "Weather"), temperature=-3, humidity=84, wind_speed=11, temperature_unit="°C")
        for key, uk, en, st in [("evening_lights", "Вечірнє світло", "Evening lights", "on"), ("away_heating", "Опалення, коли нікого немає", "Heating when away", "on"),
                                ("leak_alarm", "Протікання: перекрити воду й сповістити", "Leak: close water and notify", "on"), ("night_mode", "Нічний режим", "Night mode", "on"),
                                ("garden_watering", "Полив саду", "Garden watering", "off")]:
            self.add(f"automation.{key}", st, t(uk, en), last_triggered=_now(-7200), mode="single", id=key, ago=86400)
        self.add("sensor.backup_last_successful_automatic_backup", _now(-9 * 3600), t("Остання вдала автоматична копія", "Last successful automatic backup"), device_class="timestamp")
        self.add("sensor.backup_next_scheduled_automatic_backup", _now(15 * 3600), t("Наступна автоматична копія", "Next scheduled automatic backup"), device_class="timestamp")
        notes = "https://www.home-assistant.io/blog/"
        for eid, name, cur, new, extra in [
            ("update.home_assistant_core_update", "Home Assistant Core", VERSION, NEXT, {"release_url": notes, "supported_features": 23}),
            ("update.home_assistant_operating_system_update", "Home Assistant Operating System", "18.4", "18.4", {"supported_features": 3}),
            ("update.home_assistant_supervisor_update", "Home Assistant Supervisor", "2026.12.2", "2026.12.2", {"supported_features": 1}),
            ("update.zigbee2mqtt_update", "Zigbee2MQTT", "2.14.3", "2.14.4", {"supported_features": 25, "release_url": "https://github.com/Koenkk/zigbee2mqtt/releases"}),
            ("update.mosquitto_broker_update", "Mosquitto broker", "6.5.2", "6.5.2", {"supported_features": 25}),
            ("update.adaptive_lighting_update", "Adaptive Lighting", "1.26.0", "1.27.1", {"supported_features": 23, "release_url": "https://github.com/basnijholt/adaptive-lighting/releases"}),
            ("update.kitchen_counter_strip_firmware", f"{a('kitchen')}: {t('підсвітка стільниці', 'counter strip')}", "0.15.3", "0.16.0", {"supported_features": 5, "device_class": "firmware"}),
        ]:
            self.add(eid, "on" if cur != new else "off", name, installed_version=cur, latest_version=new, in_progress=False, skipped_version=None, auto_update=False,
                     title=name, release_summary=None, entity_picture=None, **extra)

    # ---- читання ----
    def config(self) -> dict:
        return {"version": VERSION, "location_name": self.t("Демо-дім", "Demo home"), "time_zone": "Europe/Kyiv", "country": "UA", "language": "en" if self.en else "uk",
                "components": ["hassio", "backup", "mqtt", "zha", "update", "automation", "person", "sun", "weather", "system_health", "repairs", "otbr"],
                "state": "RUNNING", "unit_system": {"temperature": "°C", "length": "km"}, "config_dir": "/config", "safe_mode": False, "recovery_mode": False,
                "latitude": 0, "longitude": 0, "elevation": 0, "currency": "UAH", "external_url": None, "internal_url": None}

    def entries(self) -> list[dict]:
        t = self.t
        rows = [("entry_zigbee", "mqtt", "Zigbee2MQTT", "loaded", None), ("entry_sun", "sun", t("Сонце", "Sun"), "loaded", None), ("entry_met", "met", t("Погода", "Weather"), "loaded", None),
                ("entry_backup", "backup", "Backup", "loaded", None), ("entry_inverter", "demo_inverter", t("Інвертор", "Inverter"), "loaded", None),
                ("entry_meter", "demo_meter", t("Лічильник на вводі", "Mains meter"), "loaded", None), ("entry_tv", "demo_tv", t("Телевізор", "TV"), "setup_retry", t("пристрій не відповідає", "the device does not answer")),
                ("entry_al", "adaptive_lighting", "Adaptive Lighting", "loaded", None), ("entry_thread", "otbr", "Open Thread Border Router", "loaded", None)]
        rows = [(i, d, n, "loaded", None) if i in self.reloaded else (i, d, n, s, r) for i, d, n, s, r in rows]
        return [{"entry_id": i, "domain": d, "title": n, "state": s, "reason": r, "disabled_by": None, "source": "user", "supports_options": False, "supports_unload": True,
                 "supports_remove_device": False, "supports_reconfigure": False, "pref_disable_new_entities": False, "pref_disable_polling": False, "error_reason_translation_key": None,
                 "error_reason_translation_placeholders": None, "num_subentries": 0} for i, d, n, s, r in rows]

    def addons(self) -> list[dict]:
        z2m = self.states["update.zigbee2mqtt_update"]["attributes"]["installed_version"]      # те саме, що каже сутність оновлення
        rows = [("core_mosquitto", "Mosquitto broker", "6.5.2", "6.5.2", "started"), ("zigbee2mqtt", "Zigbee2MQTT", z2m, "2.14.4", "started"),
                ("core_ssh", "Terminal & SSH", "10.1.0", "10.1.0", "started"), ("core_samba", "Samba share", "12.6.0", "12.6.0", "started"),
                ("core_openthread_border_router", "OpenThread Border Router", "2.16.1", "2.16.1", "started"), ("esphome", "ESPHome Device Builder", "2026.12.1", "2026.12.1", "stopped")]
        return [{"slug": s, "name": n, "version": v, "version_latest": l, "state": st, "update_available": v != l, "repository": "core", "description": "", "icon": False, "logo": False,
                 "advanced": False, "stage": "stable", "build": False, "available": True, "url": None, "detached": False, "homeassistant": None} for s, n, v, l, st in rows]

    def supervisor(self, endpoint: str):
        e = endpoint.split("?")[0].rstrip("/")
        if e == "/addons":
            return {"addons": self.addons(), "repositories": []}
        if e.startswith("/addons/") and e.endswith("/info"):
            slug = e.split("/")[2]
            a = next((x for x in self.addons() if x["slug"] == slug), None)
            return {**a, "boot": "auto", "watchdog": True, "auto_update": False, "hostname": slug.replace("_", "-"), "options": {}, "ingress": False} if a else None
        if e.startswith("/addons/") and e.endswith("/stats"):
            return {"cpu_percent": 1.4, "memory_usage": 96 * 2**20, "memory_limit": 8 * 2**30, "memory_percent": 1.2, "network_rx": 0, "network_tx": 0, "blk_read": 0, "blk_write": 0}
        if e.startswith("/addons/") and e.endswith("/logs"):
            return ""
        if e == "/os/info":
            return {"version": "18.4", "version_latest": "18.4", "update_available": False, "board": "generic-x86-64", "boot": "A", "data_disk": "demo-disk"}
        if e == "/host/info":
            return {"hostname": "demo-home", "operating_system": "Home Assistant OS 18.4", "kernel": "6.12", "disk_total": 234.0, "disk_used": 61.5, "disk_free": 172.5,
                    "chassis": "embedded", "cpe": "", "deployment": "production", "features": ["reboot", "shutdown"], "boot_timestamp": int((self.started - 9 * 86400) * 1e6)}
        if e == "/core/info":
            return {"version": VERSION, "version_latest": NEXT, "update_available": True, "arch": "amd64", "machine": "generic-x86-64", "boot": True, "ip_address": "172.30.32.1"}
        if e == "/core/stats" or e == "/supervisor/stats":
            return {"cpu_percent": 3.1, "memory_usage": 910 * 2**20, "memory_limit": 8 * 2**30, "memory_percent": 11.1}
        if e == "/supervisor/info":
            return {"version": "2026.12.2", "version_latest": "2026.12.2", "update_available": False, "channel": "stable", "arch": "amd64", "healthy": True, "supported": True}
        if e == "/info":
            return {"supervisor": "2026.12.2", "homeassistant": VERSION, "hassos": "18.4", "hostname": "demo-home", "machine": "generic-x86-64", "arch": "amd64", "channel": "stable",
                    "supported": True, "docker": "28.0.4", "operating_system": "Home Assistant OS 18.4", "state": "running", "timezone": "Europe/Kyiv"}
        if e in ("/backups", "/backups/info"):
            return {"backups": [{"slug": f"demo{i}", "name": f"Automatic backup {VERSION}", "date": _now(-(i * 24 + 9) * 3600), "type": "full", "size": 1.9 + i / 20, "size_bytes": int((1.9 + i / 20) * 2**30),
                                 "protected": True, "compressed": True, "location": None, "locations": [None], "content": {"homeassistant": True, "addons": [], "folders": []}} for i in range(5)],
                    "days_until_stale": 30}
        if e == "/resolution/info":
            return {"unsupported": [], "unhealthy": [], "issues": [], "suggestions": [], "checks": []}
        if e == "/network/info":
            return {"interfaces": [{"interface": "end0", "type": "ethernet", "enabled": True, "connected": True, "primary": True, "ipv4": {"address": ["192.0.2.10/24"], "gateway": "192.0.2.1"}}],
                    "host_internet": True, "supervisor_internet": True}
        if e == "/store":
            return {"addons": [], "repositories": []}
        return None

    def ws(self, cmd: dict):
        """Відповідь на команду WebSocket: (успіх, результат, подія | None)."""
        kind = cmd.get("type", "")
        if kind == "auth/current_user":
            return True, {"id": "demo", "name": "Demo", "is_owner": True, "is_admin": True, "credentials": [], "mfa_modules": [{"id": "totp", "name": "Authenticator app", "enabled": True}]}, None
        if kind == "config/auth/list":
            return True, [{"id": "demo", "name": "Demo", "username": "demo", "is_owner": True, "is_active": True, "local_only": True, "system_generated": False, "group_ids": ["system-admin"],
                           "credentials": [{"type": "homeassistant"}]}], None
        if kind == "auth/refresh_tokens":
            return True, [{"id": "demo-token", "type": "long_lived_access_token", "client_name": "Mozok", "client_id": None, "client_icon": None, "created_at": _now(-20 * 86400), "last_used_at": _now(-60),
                           "last_used_ip": None, "is_current": True, "expire_at": None, "auth_provider_type": "homeassistant"}], None
        if kind == "system_health/info":
            return True, None, {"type": "initial", "data": {"homeassistant": {"info": {"version": VERSION, "installation_type": "Home Assistant OS", "dev": False, "hassio": True,
                                                                                         "docker": True, "user": "root", "virtualenv": False, "python_version": "3.14.2",
                                                                                         "os_name": "Linux", "os_version": "6.12", "arch": "x86_64", "timezone": "Europe/Kyiv",
                                                                                         "config_dir": "/config"}}}}
        if kind == "supervisor/api":
            if str(cmd.get("method", "get")).lower() != "get":
                self.calls.append({"t": time.time(), "supervisor": cmd.get("endpoint"), "method": cmd.get("method")})
                return True, {}, None
            res = self.supervisor(str(cmd.get("endpoint", "")))
            return (res is not None), res, None
        if kind == "config/area_registry/list":
            return True, [{"area_id": k, "name": self.t(u, e), "aliases": [], "floor_id": None, "icon": None, "labels": [], "picture": None} for k, u, e in AREAS], None
        if kind == "config/device_registry/list":
            return True, self.devices, None
        if kind == "config/entity_registry/list":
            return True, self.entities, None
        if kind in ("config/floor_registry/list", "config/label_registry/list", "config/category_registry/list"):
            return True, [], None
        if kind == "repairs/list_issues":
            return True, {"issues": self.issues}, None
        if kind == "manifest/list":
            return True, [{"domain": "adaptive_lighting", "name": "Adaptive Lighting", "is_built_in": False, "version": self.states["update.adaptive_lighting_update"]["attributes"]["installed_version"],
                           "documentation": "https://github.com/basnijholt/adaptive-lighting", "codeowners": [], "requirements": [], "dependencies": [], "integration_type": "hub"},
                          {"domain": "mqtt", "name": "MQTT", "is_built_in": True, "documentation": "https://www.home-assistant.io/integrations/mqtt", "codeowners": [], "requirements": [],
                           "dependencies": [], "integration_type": "service"}], None
        if kind == "hacs/repositories/list":
            return True, [{"id": "1", "full_name": "basnijholt/adaptive-lighting", "name": "Adaptive Lighting", "category": "integration", "installed": True, "domain": "adaptive_lighting",
                           "installed_version": "1.26.0", "available_version": "1.27.1", "pending_upgrade": True}], None
        if kind == "update/release_notes":
            eid = cmd.get("entity_id", "")
            return True, self.notes(eid), None
        if kind == "system_log/list":
            return True, [{"name": "homeassistant.components.demo_tv", "message": [self.t("Телевізор не відповідає, спробую пізніше", "The TV does not answer, will retry later")], "level": "WARNING",
                           "source": ["components/demo_tv/__init__.py", 42], "timestamp": time.time() - 1800, "exception": "", "count": 6, "first_occurred": time.time() - 5 * 3600}], None
        if kind == "trace/list":
            keep = ("trace", "config")
            return True, [{k: v for k, v in r.items() if k not in keep} for r in self.runs(str(cmd.get("item_id") or ""))] if cmd.get("domain") == "automation" else [], None
        if kind == "trace/get":
            run = next((r for r in self.runs(str(cmd.get("item_id") or "")) if r["run_id"] == cmd.get("run_id")), None) if cmd.get("domain") == "automation" else None
            return run is not None, run, None
        if kind == "recorder/statistics_during_period" and cmd.get("period") == "day":
            return True, {e: self.daily(e) for e in cmd.get("statistic_ids") or [] if e.endswith("_battery") and e in self.states}, None
        if kind in ( "search/related", "logbook/get_events", "recorder/statistics_during_period"):
            return True, [] if kind != "search/related" else {}, None
        if kind == "validate_config":
            return True, {k: {"valid": True, "error": None} for k in ("triggers", "conditions", "actions") if k in cmd}, None
        if kind == "otbr/info":
            return True, {"demo": {"active_dataset_tlvs": None, "border_agent_id": "demo", "channel": 15, "extended_address": "demo", "url": "http://core-openthread-border-router:8081"}}, None
        if kind == "get_states":
            return True, list(self.states.values()), None
        if kind == "get_config":
            return True, self.config(), None
        if kind == "get_services":
            return True, self.services(), None
        return False, None, None

    def daily(self, entity_id: str) -> list[dict]:
        """Розряд батарейки за 90 діб до нинішнього рівня; у ванній її замінено 20 днів тому, на подвір'ї сідає найшвидше."""
        end, today = float(self.states[entity_id]["state"]), int(time.time() // 86400)
        per_day = 0.75 if "yard" in entity_id else 0.02
        level = lambda ago: 22 + ago * 0.3 if "bath" in entity_id and ago > 20 else min(100.0, end + ago * per_day)      # noqa: E731
        return [{"start": (today - ago) * 86400000, "end": (today - ago + 1) * 86400000, "mean": round(level(ago), 1)} for ago in range(90, 0, -1)]

    def notes(self, entity_id: str) -> str:
        t = self.t
        if "core" in entity_id:
            return t("## Що нового\n\n- Нова картка енергії на панелі.\n- Швидший запуск інтеграцій.\n\n## Зміни, що ламають сумісність\n\n- **MQTT:** застарілий параметр `value_template` у старих YAML-описах світильників більше не читається.\n- **Шаблони:** `states.sensor.x.state_with_unit` прибрано, є `state_with_unit` як фільтр.\n",
                     "## What's new\n\n- A new energy card on the dashboard.\n- Faster integration start-up.\n\n## Breaking changes\n\n- **MQTT:** the deprecated `value_template` option in old YAML light definitions is no longer read.\n- **Templates:** `states.sensor.x.state_with_unit` is removed; use the `state_with_unit` filter.\n")
        if "zigbee2mqtt" in entity_id:
            return t("## 2.14.4\n\n- Виправлено: датчики клімату інколи надсилали вологість 0 %.\n- Нові пристрої: три розетки й один термостат.\n", "## 2.14.4\n\n- Fixed: climate sensors sometimes reported 0 % humidity.\n- New devices: three sockets and a thermostat.\n")
        if "adaptive" in entity_id:
            return t("## 1.27.1\n\n- Плавніший перехід після заходу сонця.\n- Потрібен перезапуск Home Assistant після оновлення.\n", "## 1.27.1\n\n- Smoother transition after sunset.\n- Home Assistant must be restarted after the update.\n")
        return t("Дрібні виправлення.", "Minor fixes.")

    def services(self) -> dict:
        one = lambda *names: {n: {"name": n, "description": "", "fields": {}} for n in names}
        return {"light": one("turn_on", "turn_off", "toggle"), "switch": one("turn_on", "turn_off", "toggle"), "climate": one("set_temperature", "set_hvac_mode"),
                "cover": one("open_cover", "close_cover", "set_cover_position"), "automation": one("trigger", "turn_on", "turn_off", "reload"),
                "homeassistant": one("restart", "turn_on", "turn_off", "toggle", "update_entity", "reload_config_entry"), "update": one("install", "skip"),
                "persistent_notification": one("create", "dismiss"), "notify": one("persistent_notification"), "hassio": one("addon_restart", "host_reboot", "addon_start", "addon_stop"),
                "backup": one("create_automatic"), "media_player": one("turn_on", "turn_off")}

    # ---- зміни: лише у власній пам'яті ----
    def call(self, domain: str, service: str, data: dict) -> list:
        self.calls.append({"t": time.time(), "service": f"{domain}.{service}", "data": data})
        ids = data.get("entity_id") or []
        ids = [ids] if isinstance(ids, str) else list(ids)
        if (domain, service) in (("homeassistant", "restart"), ("hassio", "host_reboot")):
            self.down_until = time.time() + 8
            self.issues = []
        elif (domain, service) == ("update", "install"):
            for eid in ids:
                s = self.states.get(eid)
                if s:
                    s["attributes"]["installed_version"] = s["attributes"]["latest_version"]
                    s["state"] = "off"
                    if "adaptive" in eid:      # стороння інтеграція: після оновлення HA просить перезапуск
                        self.issues = [{"domain": "homeassistant", "issue_id": "restart_required_adaptive_lighting", "severity": "warning", "ignored": False, "is_fixable": True,
                                        "translation_key": "restart_required", "translation_placeholders": {"name": "Adaptive Lighting"}, "created": _now(), "dismissed_version": None,
                                        "breaks_in_ha_version": None, "issue_domain": "adaptive_lighting", "learn_more_url": None}]
        elif service in ("turn_on", "turn_off", "toggle"):
            for eid in ids:
                s = self.states.get(eid)
                if s and s["state"] in ("on", "off"):
                    s["state"] = "on" if service == "turn_on" or (service == "toggle" and s["state"] == "off") else "off"
                    s["last_changed"] = s["last_updated"] = _now()
        return []


def _shape(entity_id: str, base: float, at: float, k: int) -> float:
    """Правдоподібна доба для графіка: споживання з ранковим і вечірнім піком, сонце вдень, батарея повільно."""
    hour = (datetime.datetime.fromtimestamp(at).hour + datetime.datetime.fromtimestamp(at).minute / 60)
    bump = lambda centre, width: math.exp(-((hour - centre) / width) ** 2)   # noqa: E731
    if k == 95:
        return base
    if "solar" in entity_id:
        return round(2600 * bump(12.5, 2.6) * (0.8 + 0.2 * math.sin(k * 1.7)), 0)
    if "power" in entity_id:
        return round(420 + 1500 * bump(7.5, 1.2) + 2300 * bump(19.5, 2.0) + 180 * math.sin(k * 0.9) ** 2, 0)
    if "battery" in entity_id:
        return round(min(100, max(20, 55 + 35 * bump(15, 4) - 25 * bump(21, 3))), 0)
    return round(base + math.sin(k / 6) * max(0.4, abs(base) * 0.04), 2)


def app_for(home: Home) -> Starlette:
    def guard(fn):
        async def inner(request):
            await request.body()      # відповідь поверх непрочитаного тіла Windows обриває (WinError 10053)
            if time.time() < home.down_until:
                return PlainTextResponse("restarting", status_code=503)
            if request.headers.get("authorization") != f"Bearer {TOKEN}":
                return PlainTextResponse("401: Unauthorized", status_code=401)
            return await fn(request)
        return inner

    async def root(request):
        return JSONResponse({"message": "API running."})

    async def config(request):
        return JSONResponse(home.config())

    async def states(request):
        return JSONResponse(list(home.states.values()))

    async def state(request):
        s = home.states.get(request.path_params["entity_id"])
        return JSONResponse(s) if s else JSONResponse({"message": "Entity not found."}, status_code=404)

    async def entries(request):
        return JSONResponse(home.entries())

    async def entry_reload(request):
        home.calls.append({"t": time.time(), "reload": request.path_params["entry_id"]})
        if not any(e["entry_id"] == request.path_params["entry_id"] for e in home.entries()):
            return JSONResponse({"message": "Invalid entry specified"}, status_code=404)
        home.reloaded.add(request.path_params["entry_id"])
        return JSONResponse({"require_restart": False})

    async def automation(request):
        key = request.path_params["key"]
        if request.method == "POST":
            try:
                cfg = await request.json()
            except ValueError:
                cfg = None
            if not isinstance(cfg, dict):
                return JSONResponse({"message": "Invalid JSON specified"}, status_code=400)
            home.save_automation(key, cfg)
            return JSONResponse({"result": "ok"})
        if request.method == "DELETE":
            return JSONResponse({"result": "ok"}) if home.drop_automation(key) else JSONResponse({"message": "Resource not found"}, status_code=404)
        cfg = home.automations.get(key)
        return JSONResponse(cfg) if cfg else JSONResponse({"message": "Resource not found"}, status_code=404)

    async def services(request):
        return JSONResponse([{"domain": d, "services": s} for d, s in home.services().items()])

    async def service(request):
        try:
            data = await request.json()
        except ValueError:
            data = {}
        return JSONResponse(home.call(request.path_params["domain"], request.path_params["service"], data if isinstance(data, dict) else {}))

    async def check_config(request):
        home.calls.append({"t": time.time(), "check_config": True})
        return JSONResponse({"result": "valid", "errors": None, "warnings": None})

    async def template(request):
        return PlainTextResponse("")

    async def history(request):
        """Рівна історія з невеликою хвилею: графікам є що показати."""
        ids = [i for i in request.query_params.get("filter_entity_id", "").split(",") if i]
        out, now = [], time.time()
        for eid in ids:
            s = home.states.get(eid)
            if not s:
                continue
            try:
                base = float(s["state"])
            except ValueError:
                out.append([{"entity_id": eid, "state": s["state"], "attributes": s["attributes"], "last_changed": _now(-86400)}])
                continue
            out.append([{"entity_id": eid, "state": s["state"] if k == 95 else str(_shape(eid, base, now - (95 - k) * 900, k)), "attributes": s["attributes"] if k == 0 else {},
                         "last_changed": datetime.datetime.fromtimestamp(now - (95 - k) * 900, datetime.timezone.utc).isoformat()} for k in range(96)])
        return JSONResponse(out)

    async def manifest(request):
        return JSONResponse({"name": "Home Assistant", "short_name": "Home Assistant"})

    async def nothing(request):
        return JSONResponse({"message": "Not found in the demo home."}, status_code=404)

    async def websocket(ws):
        await ws.accept()
        await ws.send_json({"type": "auth_required", "ha_version": VERSION})
        try:
            first = json.loads(await ws.receive_text())
            if time.time() < home.down_until:
                await ws.close()             # під час перезапуску справжній HA просто не відповідає
                return
            if first.get("access_token") != TOKEN:
                await ws.send_json({"type": "auth_invalid", "message": "Invalid access token"})
                await ws.close()
                return
            await ws.send_json({"type": "auth_ok", "ha_version": VERSION})
            while True:
                cmd = json.loads(await ws.receive_text())
                ok, res, event = home.ws(cmd)
                if ok:
                    await ws.send_json({"id": cmd.get("id"), "type": "result", "success": True, "result": res})
                    if event is not None:
                        await ws.send_json({"id": cmd.get("id"), "type": "event", "event": event})
                else:
                    await ws.send_json({"id": cmd.get("id"), "type": "result", "success": False, "error": {"code": "unknown_command", "message": "Unknown command."}})
        except Exception:                    # noqa: BLE001 — клієнт пішов
            pass

    return Starlette(routes=[
        Route("/manifest.json", manifest),
        Route("/api/", guard(root)), Route("/api/config", guard(config)), Route("/api/states", guard(states)), Route("/api/states/{entity_id}", guard(state)),
        Route("/api/config/config_entries/entry", guard(entries)), Route("/api/config/config_entries/entry/{entry_id}/reload", guard(entry_reload), methods=["POST"]),
        Route("/api/config/automation/config/{key}", guard(automation), methods=["GET", "POST", "DELETE"]),
        Route("/api/services", guard(services)), Route("/api/services/{domain}/{service}", guard(service), methods=["POST"]),
        Route("/api/template", guard(template), methods=["POST"]), Route("/api/config/core/check_config", guard(check_config), methods=["POST"]), Route("/api/history/period/{start:path}", guard(history)), Route("/api/history/period", guard(history)),
        WebSocketRoute("/api/websocket", websocket),
        Route("/{rest:path}", nothing, methods=["GET", "POST", "PUT", "DELETE"]),
    ])


def serve(port: int, lang: str = "uk", home: Home | None = None):
    """Сервер uvicorn для вигаданого дому (ще не запущений)."""
    import uvicorn
    return uvicorn.Server(uvicorn.Config(app_for(home or Home(lang)), host="127.0.0.1", port=port, log_level="warning", access_log=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="A made-up home that answers like Home Assistant (for the Mozok demo).")
    ap.add_argument("--port", type=int, default=8798)
    ap.add_argument("--lang", choices=("uk", "en"), default="uk")
    args = ap.parse_args()
    print(f"demo home: http://127.0.0.1:{args.port}  token: {TOKEN}")
    asyncio.run(serve(args.port, args.lang).serve())

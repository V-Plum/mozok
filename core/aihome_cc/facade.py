"""Фасад (service layer) — ЄДИНИЙ інтерфейс, який читають/пишуть усі адаптери.

Двигуни оновлюють сюди свій стан (update_engine); адаптери (HTTP/MQTT/MCP)
читають status()/telemetry() і викликають control (set_config) — так фронтенд
ніколи не чіпає двигуни напряму. Джерело правди конфіга — Config.

Anti-zombie: mark_alive() кличе головний цикл кожні core.alive_tick_sec.
heartbeat-публікація дивиться на alive_age() — якщо цикл завис, вік росте,
heartbeat зупиняється → HA бачить offline (ловить зомбі, а не лише мертвий процес).
"""
from __future__ import annotations
import json
import pathlib
import threading
import time

from . import paths
from .config import Config
from .events import AlertBus


class ServiceFacade:
    def __init__(self, config: Config, bus: AlertBus, log=None):
        self.config = config
        self.bus = bus
        self._log = log
        self._lock = threading.Lock()
        self._started = time.time()
        self._last_alive = time.time()
        self._engines: dict[str, dict] = {}   # name -> {health, last_run, telemetry, ...}
        self._engine_objs: dict[str, object] = {}
        self._mute_file = paths.STATE / "mute.json"
        self._mute = self._load_mute()        # None | час закінчення (0 = до скасування)
        self.actions = None                   # ActionRegistry — ставить ядро
        self.journal = None                   # Journal — ставить ядро
        self.telegram = None                  # TelegramSettings — ставить ядро
        self.adapt = None                     # adapt.Adapt (AH-197): чим цей Mozok відрізняється від стандартного
        self.tg_approve = None                # TgApprove (AH-170): схвалення в приватному чаті; None — агентів вимкнено
        self.checks = None                    # CheckRegistry — ставить ядро
        self.jobs = None                      # JobRegistry — ставить ядро
        self.web = None                       # WebAccess — ставить ядро
        self.push = None                      # web_push.WebPush — сповіщення на під'єднані телефони (AH-210)
        self.agents = None                    # AgentRegistry — ставить ядро
        self.mcp = None                       # McpRegistry — ставить ядро
        self.gateway = None                   # AgentGateway — ставить ядро
        self.ops = None                       # HaOps — ставить ядро
        self.model = None                     # data.HouseModel — ставить ядро
        self.home = None                      # home.Link — ставить ядро
        self.voice = None                     # voice.Voice — ставить ядро (AH-196)
        self.incidents = None                 # incidents.Incidents — пов'язані збої однією подією (AH-202)
        self.errands = None                   # errands.Errands — доручення за розкладом (AH-203)
        self.chats = None                     # chats.ChatRegistry — ставить ядро (AH-174)
        self.vitals = None                    # vitals.Vitals — ставить ядро
        self.behavior = None                  # data.BehaviorData — ставить ядро
        self.updates = None                   # Updates — ставить ядро
        self.reviews = None                   # update_review.Reviews — висновки агентів про оновлення (AH-249)
        self.protect = None                   # protect.Protect — що власник закрив від агентів (AH-256)
        self.backups = None                   # Backups — ставить ядро
        self.plugins = None                   # plugins.Plugins — ставить ядро (AH-159)
        self.links = None                     # mcp_http.Links — ставить ядро

    # ---- двигуни (для дій «запустити зараз») ----
    def register_engine(self, name: str, engine) -> None:
        self._engine_objs[name] = engine

    def run_engine_now(self, name: str) -> bool:
        e = self._engine_objs.get(name)
        return bool(e and hasattr(e, "request_run") and e.request_run())

    # ---- Mute сповіщень ----
    def _load_mute(self):
        try:
            return json.loads(self._mute_file.read_text(encoding="utf-8")).get("until")
        except (OSError, ValueError):
            return None

    def mute_until(self):
        """None — сповіщення йдуть; число — Mute до цього часу (0 = до скасування)."""
        with self._lock:
            if self._mute is not None and self._mute != 0 and time.time() >= self._mute:
                self._mute = None
            return self._mute

    def set_mute(self, minutes) -> None:
        """minutes: None — зняти Mute; 0 — до скасування; N — на N хвилин."""
        until = None if minutes is None else 0 if minutes == 0 else time.time() + minutes * 60
        with self._lock:
            self._mute = until
            self._mute_file.parent.mkdir(parents=True, exist_ok=True)
            self._mute_file.write_text(json.dumps({"until": until}), encoding="utf-8")
        if self._log:
            self._log.info("Mute сповіщень: %s", "знято" if until is None else
                           "до скасування" if until == 0 else f"на {minutes} хв")

    # ---- живість (головний цикл) ----
    def mark_alive(self) -> None:
        with self._lock:
            self._last_alive = time.time()

    def alive_age(self) -> float:
        with self._lock:
            return time.time() - self._last_alive

    # ---- оновлення від двигунів ----
    def update_engine(self, name: str, snapshot: dict) -> None:
        with self._lock:
            cur = self._engines.setdefault(name, {})
            cur.update(snapshot)
            cur["updated"] = time.time()

    # ---- читання для адаптерів ----
    def status(self) -> dict:
        with self._lock:
            engines = {
                n: {
                    "health": e.get("health", "unknown"),
                    "last_run": e.get("last_run"),
                    "last_error": e.get("last_error"),
                }
                for n, e in self._engines.items()
            }
            return {
                "app": "aihome_cc",
                "uptime_sec": round(time.time() - self._started, 1),
                "alive_age_sec": round(time.time() - self._last_alive, 1),
                "engines": engines,
            }

    def telemetry(self) -> dict:
        with self._lock:
            return {n: e.get("telemetry", {}) for n, e in self._engines.items()}

    # ---- керування (control) ----
    # ЯВНИЙ білий список безпечних ключів + валідація. Небезпечне/секьюриті-критичне
    # (правило №3, secrets, enable/disable двигунів) через адаптери НЕ приймається.
    _WRITABLE = {
        "engines.watchdog.notify":              {"kind": "bool"},
        "engines.watchdog.interval_sec":        {"kind": "int", "range": (60, 3600)},
        "engines.blackout_recovery.interval_sec": {"kind": "int", "range": (60, 3600)},
        "engines.jarvis_supervisor.interval_sec": {"kind": "int", "range": (60, 3600)},
        "mqtt.heartbeat_sec":                   {"kind": "int", "range": (10, 300)},
        "mqtt.expire_after":                    {"kind": "int", "range": (30, 900)},
    }

    def set_config(self, dotted: str, value) -> tuple[bool, str]:
        spec = self._WRITABLE.get(dotted)
        if spec is None:
            return False, f"ключ '{dotted}' не дозволений для віддаленої зміни"
        if spec["kind"] == "bool":
            v = str(value).strip().lower() in ("1", "true", "on", "yes")
        else:  # int + діапазон
            try:
                v = int(float(value))
            except (TypeError, ValueError):
                return False, "очікується число"
            lo, hi = spec["range"]
            if not (lo <= v <= hi):
                return False, f"поза межами [{lo}, {hi}]"
        self.config.set(dotted, v)
        if self._log:
            self._log.info("config змінено через фасад: %s = %r", dotted, v)
        return True, "ok"

    def writable_state(self, dotted: str):
        """Поточне значення керованого ключа (для публікації стану в HA)."""
        return self.config.get(dotted)

    # ---- Behavior Analytics Фаза B (аналітика над стором колектора) ----
    def query_behavior(self, dimension="role", hours=24, top=15, zone=None, role=None):
        from . import behavior_query
        return behavior_query.query(dimension, hours, top, zone, role)

    def behavior_summary(self, hours=24, top=10):
        from . import behavior_query
        return behavior_query.summary(hours, top)

    # ---- Behavior Analytics Фаза C (патерни й кандидати причинності) ----
    def behavior_patterns(self, hours=168, window_sec=120, min_support=5,
                          min_lift=2.0, top=25, zone=None, role=None,
                          exclude_automated=False):
        from . import behavior_patterns
        return behavior_patterns.sequences(
            hours=hours, window_sec=window_sec, min_support=min_support,
            min_lift=min_lift, top=top, zone=zone, role=role,
            exclude_automated=exclude_automated)

    def behavior_report(self, hours=336, window_sec=180, min_support=8,
                        min_lift=4.0, top=40):
        from . import behavior_patterns
        return behavior_patterns.report(
            hours=hours, window_sec=window_sec, min_support=min_support,
            min_lift=min_lift, top=top)

    def trigger_maintenance(self, which: str = "self", minutes: int = 30) -> tuple[bool, str]:
        """Виставити «вікно тиші» (реюз watchdog\\maintenance.py). which: 'self'|'ha'."""
        if which not in ("self", "ha"):
            return False, "which має бути 'self' або 'ha'"
        minutes = max(1, min(int(minutes or 30), 720))
        if not paths.house("watchdog", "maintenance.py").is_file():
            from . import generic_watch
            until = time.time() + minutes * 60
            generic_watch.set_quiet(which, until)
            return True, f"maintenance '{which}' до {time.strftime('%H:%M:%S', time.localtime(until))}"
        try:
            import sys as _sys, importlib, datetime as _dt
            wd_dir = str(paths.house("watchdog"))
            if wd_dir not in _sys.path:
                _sys.path.insert(0, wd_dir)
            m = importlib.import_module("maintenance")
            until = _dt.datetime.now() + _dt.timedelta(minutes=minutes)
            if which == "self":
                m.set_local("self_until", until.timestamp())
                m.set_ha_datetime("input_datetime.watchdog_maintenance_until", until)
            else:
                m.set_local("ha_until", until.timestamp())
                m.set_ha_datetime("input_datetime.ha_maintenance_until", until)
            if self._log:
                self._log.info("maintenance '%s' на %d хв (до %s)", which, minutes,
                               until.strftime("%H:%M:%S"))
            return True, f"maintenance '{which}' до {until:%H:%M:%S}"
        except Exception as e:
            if self._log:
                self._log.warning("trigger_maintenance помилка: %r", e)
            return False, repr(e)

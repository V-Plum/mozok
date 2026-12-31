"""Двигун «вартовий» — повний порт watchdog.watchdog у ядро.

Імпортує наявний `watchdog.py` (файл не чіпаємо — fallback), викликає ті самі
check_*, але НОТИФІКАЦІЇ йдуть через шину алертів → Notifier (гейтовано), а не
напряму. Логіка = main() старого вартового:

  • HA-down: wd.check_ha_reachable() — терпимо ~3хв (6×30с) перед вироком, як стара
    задача (щоб короткий ребут HA не спричинив хибну паніку); поважає maintenance-
    вікна; edge-trigger; канал telegram_direct (source='ha', бо HA лежить).
  • HA живий → (якщо authoritative) write_heartbeat + структурні перевірки
    (Frigate/диск/система/Solarman/Thread/інтеграції/HA-internet), edge-trigger.
  • mute_notify_prefixes: муті-ключі лише в лог/телеметрію, без нотифікації.
  • стан персиститься (свій state-файл; перший запуск сідиться зі старого
    watchdog/state.json) → рестарт ядра не перевисилає активні проблеми.

`authoritative` (=engines.watchdog.notify): False → лише спостереження (heartbeat
НЕ пишемо, нотифікації DRY). True (CUTOVER) → пишемо heartbeat, Notifier шле.
"""
from __future__ import annotations
import importlib
import json
import pathlib
import sys
import time

from .. import generic_watch, paths
from .base import Engine
from ..events import Alert, NEW, RESOLVED

_WATCHDOG_DIR = str(paths.house("watchdog"))
_CC_STATE = paths.STATE / "watchdog_state.json"


class WatchdogEngine(Engine):
    name = "watchdog"

    def __init__(self, facade, log, interval_sec=900, interval_key=None):
        super().__init__(facade, log, interval_sec, interval_key=interval_key)
        self._wd = None
        self._prev_problems: dict[str, str] = {}
        self._prev_frigate_high: list = []
        self._prev_solar_unavail = False
        self._ha_down = False
        self._refused = False
        # Нові проблеми інтеграцій, що чекають другого запуску поспіль (дебаунс, 11.10.2026).
        self._pending: set[str] = set()
        # Стан самолікування камер (cam_streak/cam_stage/frigate_restart_at) — для wd.check_cameras.
        self._cam_state: dict = {}
        self._wd_mtime = None
        self._checks: dict[str, dict] = {}   # останній результат кожної перевірки
        self._load_state()

    def _load(self):
        """watchdog.py — з перечитуванням при зміні файла (як jarvis_engine): правки списків
        (SLEEPY_DOMAINS, KNOWN_OFFLINE) діють без рестарту ядра."""
        path = pathlib.Path(_WATCHDOG_DIR) / "watchdog.py"
        if not path.is_file():           # дім без власних скриптів — загальний вартовий
            self._wd = generic_watch
            return self._wd
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = None
        if self._wd is None:
            if _WATCHDOG_DIR not in sys.path:
                sys.path.insert(0, _WATCHDOG_DIR)
            self._wd = importlib.import_module("watchdog")
            self._wd_mtime = mtime
        elif mtime is not None and mtime != self._wd_mtime:
            try:
                self._wd = importlib.reload(self._wd)
                self.log.info("вартовий: watchdog.py змінився — перечитано")
            except Exception as e:
                self.log.warning("вартовий: перечитати watchdog.py не вдалось: %r", e)
            self._wd_mtime = mtime
        return self._wd

    def _load_state(self):
        st = None
        try:
            if _CC_STATE.exists():
                st = json.loads(_CC_STATE.read_text(encoding="utf-8"))
        except Exception:
            st = None
        if st is None:  # одноразовий сід зі старого state.json (чистий cutover)
            try:
                old = pathlib.Path(_WATCHDOG_DIR) / "state.json"
                if old.exists():
                    st = json.loads(old.read_text(encoding="utf-8"))
                    self.log.info("вартовий: стан засіяно зі старого state.json")
            except Exception:
                st = None
        if st:
            self._prev_problems = st.get("problems", {}) or {}
            self._ha_down = bool(st.get("ha_down", False))
            self._prev_frigate_high = st.get("frigate_high", []) or []
            self._prev_solar_unavail = bool(st.get("solarman_unavail", False))
            self._refused = bool(st.get("ha_refused", False))
            self._pending = set(st.get("pending", []) or [])
            self._cam_state = st.get("cam", {}) or {}

    def _save_state(self):
        try:
            _CC_STATE.parent.mkdir(parents=True, exist_ok=True)
            _CC_STATE.write_text(json.dumps({
                "ha_down": self._ha_down, "ha_refused": self._refused, "problems": self._prev_problems,
                "frigate_high": self._prev_frigate_high,
                "solarman_unavail": self._prev_solar_unavail,
                "pending": sorted(self._pending),
                "cam": self._cam_state,
            }, ensure_ascii=False), encoding="utf-8")
        except Exception as e:
            self.log.warning("вартовий: state save помилка: %r", e)

    def _emit(self, key, message, severity, kind, source="watchdog"):
        self.facade.bus.publish(Alert(key=key, message=message, severity=severity,
                                      kind=kind, source=source))

    def _drop(self, keys: list[str]) -> None:
        """Зняти відомі проблеми тихо: за ними більше не стежать, тож «Відновлено» було б неправдою."""
        for k in keys:
            del self._prev_problems[k]
        store = getattr(self.facade, "incidents", None)
        if keys and store is not None:            # AH-202: в інциденті вони не «лишились»
            try:
                store.withdraw(keys)
            except Exception as e:                # noqa: BLE001
                self.log.warning("вартовий: інцидент не оновлено: %r", e)

    def tick(self) -> dict:
        wd = self._load()
        if wd is generic_watch and not generic_watch.link.configured():
            if generic_watch.link.unsure():      # сховище паролів ще не відповіло: дім не від'єднали, стан і тривоги лишаються
                return {"ha_reachable": None, "not_configured": True, "problem_count": len(self._prev_problems), "problems": self._prev_problems,
                        "ha_down": self._ha_down, "checks": self._checks, "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")}
            if self._ha_down or self._refused or self._prev_problems or self._pending:      # від'єднали: за цим більше не стежимо,
                gone = ["ha:down", "ha_login:refused", *self._prev_problems]      # тож і тривоги тихо знімаємо — разом із проблемами того дому
                self._ha_down = self._refused = False
                self._prev_problems, self._pending = {}, set()
                self._save_state()
                store = getattr(self.facade, "incidents", None)
                if store is not None:
                    store.withdraw(gone)
            return {"ha_reachable": None, "not_configured": True, "problem_count": 0, "problems": {}, "ha_down": False,
                    "checks": {}, "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        # authoritative читається ЖИВЦЕМ (switch «Notifications» у HA)
        authoritative = bool(self.facade.config.get("engines.watchdog.notify", False))
        mute = tuple(wd.CFG.get("mute_notify_prefixes", []))
        reachable = wd.check_ha_reachable()   # терпимо ~3хв на фейлі

        refused = "" if reachable else getattr(wd, "login_refused", str)()
        if refused:                           # HA живий, але вхід Mozok не приймає (AH-217): решті перевірок ходити нема з чим
            if self._ha_down:
                self._emit("ha:down", "✅ Home Assistant знову відповідає.", "info", RESOLVED, source="ha")
            if not self._refused:
                self._emit("ha_login:refused", refused, "critical", NEW, source="ha")
            self._ha_down, self._refused = False, True
            self._save_state()
            return {"ha_reachable": False, "login_refused": refused, "problem_count": len(self._prev_problems), "problems": self._prev_problems,
                    "ha_down": False, "checks": self._checks, "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        if self._refused and reachable:
            self._emit("ha_login:refused", "✅ Home Assistant знову приймає вхід Mozok.", "info", RESOLVED, source="ha")
            self._refused = False
        if not reachable:
            if not self._ha_down:
                if wd.in_maintenance("ha_until"):
                    self.log.info("вартовий: HA не відповідає, але вікно тиші — мовчу")
                else:
                    self._emit("ha:down",
                               "🚨 Home Assistant НЕ ВІДПОВІДАЄ (~3 хв). Вартовий (ядро "
                               "Control Center) не достукався. Перевір HA-машину/мережу.",
                               "critical", NEW, source="ha")
            self._ha_down = True
            self._save_state()
            return {"ha_reachable": False, "problem_count": len(self._prev_problems),
                    "problems": self._prev_problems, "ha_down": True, "checks": self._checks,
                    "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")}

        if self._ha_down:
            self._emit("ha:down", "✅ Home Assistant знову відповідає.", "info",
                       RESOLVED, source="ha")
        self._ha_down = False

        if authoritative:
            wd.write_heartbeat()   # input_datetime.watchdog_heartbeat (сумісність HA)

        # Перевірки — з реєстру (checks.py): кожна окремо, збій однієї не валить решту.
        reg = self.facade.checks
        mem = {"frigate_high": self._prev_frigate_high, "solarman_unavail": self._prev_solar_unavail,
               "cam": self._cam_state, "known": self._prev_problems}
        problems: dict[str, str] = {}
        results: dict[str, dict] = {}
        for c in reg.all():
            if not reg.enabled(c.id):
                # Пауза: відомі проблеми знімаємо тихо, без «Відновлено».
                self._drop([k for k in self._prev_problems if k.startswith(c.prefixes)])
                results[c.id] = {"status": "paused"}
                continue
            t0 = time.time()
            try:
                out = c.run(wd, mem, authoritative)
            except Exception as e:
                self.log.warning("вартовий: перевірка '%s' впала: %r", c.id, e)
                # Не знаємо — отже не «відновлено»: відомі проблеми цієї перевірки лишаються.
                problems.update({k: v for k, v in self._prev_problems.items() if k.startswith(c.prefixes)})
                results[c.id] = {"status": "error", "error": repr(e)[:200]}
            else:
                if out is None:
                    results[c.id] = {"status": "skipped"}
                else:
                    for k, msg in out:
                        problems[k] = msg
                    results[c.id] = {"status": "ok"}
                    if c.retired is not None:     # AH-197: власну перевірку прибрали чи змінили — її проблема не «відновилась»
                        self._drop([k for k in self._prev_problems if k.startswith(c.prefixes) and c.retired(k)])
            results[c.id].update(ran_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                                 ms=int((time.time() - t0) * 1000))
        self._prev_frigate_high = mem["frigate_high"]
        self._prev_solar_unavail = mem["solarman_unavail"]
        self._cam_state = mem["cam"]

        # Блекаут (Off-Grid) або вікно тиші HA: знеструмлені прилади/камери на негарантованих
        # лініях падають ОЧІКУВАНО (17.10.2026: три «setup_retry» в Telegram під час блекауту).
        # Такі НОВІ проблеми не сповіщаємо й не запам'ятовуємо — повернеться мережа, а вони
        # лишаться → пройдуть звичайний дебаунс і стануть проблемою. Уже відомі не чіпаємо.
        off_grid = wd._ha_state("sensor.solarman_grid_connected_status") == "Off-Grid"
        if off_grid or wd.in_maintenance("ha_until"):
            hold = getattr(wd, "HOLD_PREFIXES", ("integration:", "camera:", "frigate:"))
            if wd.in_maintenance("ha_until"):     # перезапуск HA чи її машини гасить і брокера, і Zigbee2MQTT
                hold = (*hold, "mqtt:", "zigbee:", "radio:", "thread:", "protect:stale")      # сутності ще не всі повернулись
            for k in list(problems):
                # власна перевірка мовчить лише про те, що спричиняє сам перезапуск; протікання чи спека — ні
                away = k.startswith("own:") and wd.in_maintenance("ha_until") and problems[k].endswith((": немає відповіді", " більше немає"))
                if k not in self._prev_problems and (k.startswith(hold) or away):
                    self.log.info("вартовий: %s — очікувано, без нотиф.: %s",
                                  "блекаут" if off_grid else "вікно тиші", problems.pop(k))

        # Дебаунс інтеграцій: setup_retry одразу після рестарту HA (оновлення) минає сам —
        # нова проблема інтеграції стає проблемою лише на ДРУГОМУ запуску поспіль.
        pending_now: set[str] = set()
        for k in list(problems):
            if (k.startswith("integration:") and k not in self._prev_problems
                    and k not in self._pending):
                pending_now.add(k)
                self.log.info("вартовий: очікує підтвердження: %s", problems.pop(k))
        self._pending = pending_now

        new = {k: v for k, v in problems.items() if k not in self._prev_problems}
        resolved = {k: v for k, v in self._prev_problems.items() if k not in problems}
        for k, msg in new.items():
            if mute and k.startswith(mute):
                self.log.info("вартовий: НОВА (muted, без нотиф.): %s", msg)
                continue
            # Telegram-канал будинку — лише для мешканців (власник 17.10.2026): технічне з
            # вартового НЕ критичне → лише пуш. Виняток — лише явний список у config.json.
            tg = getattr(wd, "TELEGRAM_PREFIXES", ())
            sev = "critical" if tg and k.startswith(tg) else "warning"
            self._emit(k, msg, sev, NEW)
        for k, msg in resolved.items():
            if mute and k.startswith(mute):
                self.log.info("вартовий: відновлено (muted): %s", msg)
                continue
            self._emit(k, msg, "info", RESOLVED)

        self._prev_problems = problems
        self._save_state()
        self._checks = results
        return {"ha_reachable": True, "problem_count": len(problems),
                "problems": problems, "ha_down": False, "checks": results,
                "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")}

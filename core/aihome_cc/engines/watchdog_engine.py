"""Двигун «вартовий»: проганяє ввімкнені перевірки з реєстру (checks.py) і публікує зміни в шину алертів,
а далі їх розсилає Notifier.

Функції, що говорять із домом (чи відповідає HA, вікно тиші, канали), дає загальний вартовий (generic_watch) або
власний вартовий дому з плагіна (extensions.watchdog) — двигун різниці не бачить:
  • HA не відповідає: check_ha_reachable() терпить близько 3 хв, щоб короткий перезапуск не спричинив хибної
    тривоги; вікно тиші поважає; канал прямий (source='ha', бо HA лежить);
  • HA живий → write_heartbeat() і перевірки; сповіщення — лише про зміну (нова проблема, відновлення);
  • mute_notify_prefixes: такі ключі — лише в лог і телеметрію;
  • стан зберігається: перезапуск ядра не перевисилає активних проблем.

Збій плагіна, на якому тримається дім, теж проблема, і критична: її видно й без зв'язку з Home Assistant.

`authoritative` (=engines.watchdog.notify): False → лише спостереження (heartbeat не пишемо, Notifier мовчить).
"""
from __future__ import annotations
import json
import os
import time

from .. import generic_watch, paths, quiet
from ..extensions import ext
from .base import Engine
from ..events import Alert, NEW, RESOLVED

REVIVE_GAP = 6 * 3600        # не частіше: плагін, що падає лише на старті, не має перезапускати ядро по колу
_CC_STATE = paths.STATE / "watchdog_state.json"
_OWN_KEYS = ("ha_down", "ha_refused", "problems", "pending", "plugins", "revived")      # решта ключів файла — пам'ять перевірок


class WatchdogEngine(Engine):
    name = "watchdog"

    def __init__(self, facade, log, interval_sec=900, interval_key=None):
        super().__init__(facade, log, interval_sec, interval_key=interval_key)
        self._prev_problems: dict[str, str] = {}
        self._broken: dict[str, str] = {}      # збої плагінів, про які вже сказано
        self._unheard = False                  # сказано, але надіслати не було куди
        self._revived = 0.0
        self._ha_down = False
        self._refused = False
        # Нові проблеми інтеграцій, що чекають другого запуску поспіль (дебаунс, 11.10.2026).
        self._pending: set[str] = set()
        # Пам'ять перевірок між проходами: кожна бере свій ключ (run(wd, memory, authoritative)), ядро їх не тлумачить.
        self._mem: dict = {}
        self._checks: dict[str, dict] = {}   # останній результат кожної перевірки
        self._load_state()

    def _load_state(self):
        st = None
        try:
            if _CC_STATE.exists():
                st = json.loads(_CC_STATE.read_text(encoding="utf-8"))
        except Exception:
            st = None
        if isinstance(st, dict):
            self._prev_problems = st.get("problems", {}) or {}
            self._ha_down = bool(st.get("ha_down", False))
            self._refused = bool(st.get("ha_refused", False))
            self._pending = set(st.get("pending", []) or [])
            self._broken = st.get("plugins", {}) or {}
            self._revived = float(st.get("revived") or 0)
            self._mem = {k: v for k, v in st.items() if k not in _OWN_KEYS}

    def _save_state(self) -> bool:
        for k in list(self._mem):              # плагін поклав у пам'ять те, чого не записати: решта стану від цього не гине
            try:
                json.dumps(self._mem[k])
            except (TypeError, ValueError):
                self.log.warning("вартовий: пам'ять перевірок «%s» не записується на диск", k)
                self._mem.pop(k)
        try:
            _CC_STATE.parent.mkdir(parents=True, exist_ok=True)
            _CC_STATE.write_text(json.dumps({
                **self._mem,
                "ha_down": self._ha_down, "ha_refused": self._refused, "problems": self._prev_problems,
                "pending": sorted(self._pending), "plugins": {} if self._unheard else self._broken, "revived": self._revived,
            }, ensure_ascii=False), encoding="utf-8")
            return True
        except Exception as e:
            self.log.warning("вартовий: state save помилка: %r", e)
            return False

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

    def _watch_plugins(self, wd) -> bool:
        """Сказати про збій плагіна, на якому тримається дім. True — він є: перевірок цього плагіна зараз немає."""
        plugins = getattr(self.facade, "plugins", None)
        now = plugins.broken() if plugins is not None else {}
        # Власний вартовий сам вирішує, що йде в канал мешканців: «critical» туди потрапило б, а це справа власника.
        sev = "critical" if wd is generic_watch else "warning"
        fresh = self._unheard or any(k not in self._broken for k in now)
        deaf = bool(now) and fresh and wd is generic_watch and not generic_watch.has_channel()      # входи давав сам плагін: тоді чують лише під'єднані телефони
        again = self._unheard and not deaf
        for k, msg in now.items():
            if k not in self._broken or again:
                self._emit(k, msg, sev, NEW)
        for k, msg in self._broken.items():
            if k not in now and plugins is not None and plugins.healed(k):      # змінилась лише причина — мовчки
                self._emit(k, msg, "info", RESOLVED)
        if now != self._broken or self._unheard != deaf:
            self._broken, self._unheard = now, deaf
            self._save_state()
        if now:
            self._revive(plugins)
        return bool(now)

    def _revive(self, plugins) -> None:
        """Рання фаза тепер вдається (файл виправлено чи звільнився) — перезапустити ядро, коли це нікого не обірве."""
        life = getattr(self.facade, "lifecycle", None)
        if life is None or not os.environ.get("MOZOK_SHELL_PID"):      # без оболонки ядро нікому підняти знову
            return
        if time.time() - self._revived < REVIVE_GAP or life.activity()["busy"] or not plugins.recovered():
            return
        was, self._revived = self._revived, time.time()
        if life.activity()["busy"] or not self._save_state():      # поки пробували, хтось почав працювати; або мітка не записалась — вийшло б коло
            self._revived = was
            return
        self.log.warning("вартовий: плагін дому знову завантажується — перезапускаю ядро")
        journal = getattr(self.facade, "journal", None)
        if journal is not None:
            journal.add("ядро", "plugin.revive", True, "Плагін дому знову завантажується: ядро перезапускається")
        life.shutdown(deliberate=False)

    @staticmethod
    def _hushed(wd) -> bool:
        """Вікно тиші HA — власне (extensions.quiet) або те, про яке знає вартовий: дім міг дати лише щось одне."""
        return quiet.left("ha") > 0 or wd.in_maintenance("ha_until")

    def tick(self) -> dict:
        wd = ext.watchdog(fresh=True)
        broken = self._watch_plugins(wd)
        if wd is generic_watch and not generic_watch.link.configured():
            # Сховище паролів ще не відповіло або вхід давав плагін, що не завантажився: дім не від'єднали, стан і тривоги лишаються.
            if generic_watch.link.unsure() or broken:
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
                if self._hushed(wd):
                    self.log.info("вартовий: HA не відповідає, але вікно тиші — мовчу")
                else:
                    self._emit("ha:down",
                               "🚨 Home Assistant НЕ ВІДПОВІДАЄ (~3 хв). Mozok "
                               "не достукався. Перевір HA-машину/мережу.",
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
        mem = {**self._mem, "known": self._prev_problems}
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
        self._mem = {k: v for k, v in mem.items() if k != "known" and k not in _OWN_KEYS}
        plugins = getattr(self.facade, "plugins", None)
        if broken or (plugins is not None and plugins.failed()):      # перевірок цих плагінів зараз немає: про їхні проблеми не знаємо, отже й не «відновлено»
            problems.update({k: v for k, v in self._prev_problems.items() if k not in problems and reg.owner(k) is None})

        # Дім сам каже, що збої зараз очікувані (extensions.expected: наприклад, немає світла), або триває вікно тиші HA.
        # Такі НОВІ проблеми не сповіщаємо й не запам'ятовуємо — повернеться мережа, а вони
        # лишаться → пройдуть звичайний дебаунс і стануть проблемою. Уже відомі не чіпаємо.
        excuse = ext.excuse(wd)
        hushed = self._hushed(wd)
        if excuse or hushed:
            hold = getattr(wd, "HOLD_PREFIXES", ("integration:",))
            if hushed:     # перезапуск HA чи її машини гасить і брокера, і Zigbee2MQTT
                hold = (*hold, "mqtt:", "zigbee:", "radio:", "thread:", "protect:stale")      # сутності ще не всі повернулись
            for k in list(problems):
                # власна перевірка мовчить лише про те, що спричиняє сам перезапуск; протікання чи спека — ні
                away = k.startswith("own:") and hushed and problems[k].endswith((": немає відповіді", " більше немає"))
                if k not in self._prev_problems and (k.startswith(hold) or away):
                    self.log.info("вартовий: %s — очікувано, без нотиф.: %s",
                                  excuse or "вікно тиші", problems.pop(k))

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

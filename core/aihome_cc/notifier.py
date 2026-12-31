"""Нотифікатор — підписник шини алертів: шле сповіщення вартового в ті самі канали,
що й наявний watchdog.py (єдине джерело: реюз telegram_direct / ha_notify).

Маршрутизація (як старий вартовий):
  • source='ha' (HA-down/up) → telegram_direct (НЕЗАЛЕЖНИЙ канал, бо HA лежить);
    повідомлення вже відформатоване (🚨/✅).
  • інші, kind=new      → ha_notify('⚠️ '+msg, critical = severity=='critical');
    kind=resolved       → ha_notify('✅ Відновлено: '+msg, False).
  ha_notify сам падає в telegram_direct, якщо HA недосяжний.

Налаштування із застосунку (telegram.py): маршрут «direct» шле все одразу в Telegram без HA;
токен і чат, задані в застосунку, заміняють старі з watchdog/config.json і для прямого каналу.

Гейт `enabled`: false → DRY (лог 'would send'), щоб не дублювати стару задачу під час
розробки. Cutover: enabled=true (config engines.watchdog.notify) + вимкнути «HA Watchdog».
"""
from __future__ import annotations
import importlib
import sys
import threading

from . import paths
from .events import Alert, RESOLVED

_WATCHDOG_DIR = str(paths.house("watchdog"))
# Алерти одного тику збираються й ідуть ОДНИМ повідомленням (нові) + одним (відновлені) —
# не по повідомленню на проблему (17.10.2026: три окремі «setup_retry» підряд).
_BATCH_SEC = 3.0


class Notifier:
    def __init__(self, log, config, mute_until=None, telegram=None):
        self.log = log
        self.config = config          # читаємо прапор ЖИВЦЕМ (switch «Notifications»)
        self._mute_until = mute_until or (lambda: None)   # Mute із застосунку
        self._tg = telegram           # TelegramSettings | None
        self.also = None              # AH-210: also(текст, критичне) — те саме на під'єднані телефони, навіть коли Telegram вимкнено
        self._wd = None
        self._buf: list[Alert] = []
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.config.get("engines.watchdog.notify", False))

    def _wd_mod(self):
        if self._wd is None and not paths.house("watchdog", "watchdog.py").is_file():
            from . import generic_watch
            self._wd = generic_watch
        if self._wd is None:
            if _WATCHDOG_DIR not in sys.path:
                sys.path.insert(0, _WATCHDOG_DIR)
            self._wd = importlib.import_module("watchdog")
        return self._wd

    def on_alert(self, alert: Alert):
        if alert.source == "ha":       # HA лежить — одразу й напряму
            self._send("telegram_direct", (alert.message,))
            return
        if self._mute_until() is not None:   # Mute: усе, крім «HA не відповідає», лише в лог
            self.log.info("[notify MUTED] %s", alert.message)
            return
        with self._lock:
            self._buf.append(alert)
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(_BATCH_SEC, self._flush)
            self._timer.daemon = True
            self._timer.start()

    def announce(self, text: str, critical: bool = False):
        """Готове сповіщення (інцидент, AH-202): тим самим каналом і з тим самим Mute, що й звичайні проблеми."""
        if self._mute_until() is not None:
            self.log.info("[notify MUTED] %s", text)
            return
        self._send("ha_notify", (text, critical))

    def _flush(self):
        with self._lock:
            batch, self._buf, self._timer = self._buf, [], None
        new = [a for a in batch if a.kind != RESOLVED]
        res = [a for a in batch if a.kind == RESOLVED]
        join = lambda items: (items[0].message if len(items) == 1
                              else "\n".join("• " + a.message for a in items))
        if new:
            self._send("ha_notify", ("⚠️ " + join(new), any(a.severity == "critical" for a in new)))
        if res:
            self._send("ha_notify", ("✅ Відновлено: " + join(res), False))

    def _send(self, channel, args):
        if self.also is not None:
            try:
                self.also(args[0], channel == "telegram_direct" or bool(args[1:] and args[1]))
            except Exception as e:               # noqa: BLE001 — телефон не має зірвати основного сповіщення
                self.log.warning("notify помилка (web push): %r", e)
        if not self.enabled:
            self.log.info("[notify DRY] %s%r", channel, args)
            return
        try:
            tg = self._tg
            if tg and (tg.route == "direct" or (channel == "telegram_direct" and tg.creds()[2] == "app")):
                tg.send(args[0])
                self.log.info("[notify] telegram(app)%r", args[:1])
                return
            wd = self._wd_mod()
            getattr(wd, channel)(*args)
            self.log.info("[notify] %s%r", channel, args)
        except Exception as e:
            self.log.warning("notify помилка (%s): %r", channel, e)

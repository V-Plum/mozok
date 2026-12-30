"""Серцебиття Mozok у Home Assistant без MQTT (AH-183).

Ядро раз на хвилину каже HA «працюю»: стан `sensor.mozok_state`. Значення те саме, тож у базу HA нічого не додається,
оновлюється лише позначка last_reported. Автоматизація в HA дивиться на цю позначку й б'є на сполох, коли вона застаріла.
Свідомий вихід пише `stopped`: тоді тривоги немає. Вмикається кроком майстра (config: ha.beat).
"""
from __future__ import annotations
import threading
import time

from .home import link

ENTITY, AUTOMATION = "sensor.mozok_state", "mozok_heartbeat"
PERIOD, SILENT_SEC = 60, 300


class Beat:
    def __init__(self, config, log, period: float = PERIOD):
        self.config, self.log, self.period = config, log, period
        self.last_ok: float | None = None
        self.error: str | None = None
        self._stop = threading.Event()

    def enabled(self) -> bool:
        return bool(self.config.get("ha.beat", False))

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="beat").start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self.enabled():
                self.send("running")
            self._stop.wait(self.period)

    def send(self, state: str, timeout: float = 10) -> bool:
        try:
            link.request("POST", f"/api/states/{ENTITY}", {"state": state, "attributes": {"friendly_name": "Mozok", "icon": "mdi:brain"}}, timeout=timeout)
        except Exception as e:                  # noqa: BLE001 — HA перезапускається або лежить: про це каже вартовий
            if self.error is None:
                self.log.info("серцебиття: Home Assistant не прийняв (%s)", type(e).__name__)
            self.error = type(e).__name__
            return False
        self.last_ok, self.error = time.time(), None
        return True

    def close(self, state: str) -> None:
        """Ядро завершується: stopped — свідомо, restarting — зараз повернеться."""
        self._stop.set()
        if self.enabled():
            self.send(state, timeout=2)

    def fresh(self) -> bool:
        return self.last_ok is not None and time.time() - self.last_ok < 3 * self.period


def automation(notify: list[str], lang: str = "uk") -> dict:
    """Текст автоматизації. notify — служби notify.*, які обрала людина; сповіщення всередині HA є завжди."""
    s = f"states['{ENTITY}']"
    lost = (f"{{{{ {s} is none or ({s}.state != 'stopped' and (now() - {s}.last_reported).total_seconds() > {SILENT_SEC}) }}}}")
    title, text = (("Mozok is silent", "Mozok has not reported for more than 5 minutes. Check the computer it runs on.") if lang == "en" else
                   ("Mozok мовчить", "Mozok не подає ознак життя понад 5 хвилин. Перевірте комп'ютер, на якому він працює."))
    back = "Mozok is back." if lang == "en" else "Mozok знову працює."
    call = lambda svc, msg: {"action": svc, "continue_on_error": True, "data": {"title": "Mozok", "message": msg}}
    return {
        "alias": "Mozok: heartbeat" if lang == "en" else "Mozok: серцебиття",
        "description": "Created by the Mozok setup wizard. Warns when Mozok stops reporting." if lang == "en" else
                       "Створено майстром Mozok. Попереджає, коли Mozok перестав подавати ознаки життя.",
        "mode": "single", "max_exceeded": "silent",
        "triggers": [{"trigger": "template", "value_template": lost, "id": "lost"},
                     {"trigger": "homeassistant", "event": "start", "id": "boot"}],          # Mozok міг зникнути, поки HA не працював
        "conditions": [],
        "actions": [
            {"if": [{"condition": "trigger", "id": "boot"}], "then": [{"delay": {"minutes": 6}}]},
            {"condition": "template", "value_template": lost},
            {"action": "persistent_notification.create", "data": {"notification_id": AUTOMATION, "title": title, "message": text}},
            *[call(n, text) for n in notify],
            {"wait_template": "{{ not (" + lost[3:-3].strip() + ") }}"},
            {"action": "persistent_notification.dismiss", "data": {"notification_id": AUTOMATION}},
            *[call(n, back) for n in notify],
        ],
    }

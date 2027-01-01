"""Спільне для прогонів Home Assistant: відмови, тексти підсумків і назви кроків."""
from __future__ import annotations

KEEP_RUNS = 20
# хвилин тиші й скільки чекати на завершення (с) — за видом дії
QUIET = {"core": 20, "os": 30, "host": 30, "supervisor": 10, "software": 10, "addon": 10, "entry": 0}
WAIT = {"core": 30 * 60, "os": 45 * 60, "host": 20 * 60, "supervisor": 15 * 60, "software": 20 * 60, "addon": 5 * 60, "entry": 120}


class OpsError(Exception):
    """Відмова чи збій кроку з текстом для людини."""


class OpsUnknown(OpsError):
    """Команду надіслано, а перевірити підсумок нема чим: це «невідомо», а не «не вдалося»."""


class OpsRefused(OpsError):
    """Home Assistant відповів помилкою; code — HTTP."""

    def __init__(self, text: str, code: int):
        super().__init__(text)
        self.code = code


class OpsNotSent(OpsError):
    """Відмова до команди (або HA її не прийняв): нічого не почалось, тож і вікно тиші більше не потрібне."""


HOLD_MIN = 10            # хв: найменше «тихе вікно» огляду для прогону без власного вікна тиші
KEEP_TIMES = 5           # стільки останніх часів повернення пам'ятаємо на сутність
MAX_LEARNED = 4000       # сутностей на вид прогону


def _mins(sec: float) -> int:
    return max(1, round(sec / 60))


AFTER = ["wait", "settle", "compare"]
EXTERNAL_TITLE = "Home Assistant перезапустили не з Mozok"
OUTAGE_TITLE = "Home Assistant повернувся після перерви"
EXTERNAL_BROKE = "Перевірку після перезапуску не завершено через збій у самому Mozok: {e}"
EXTERNAL_LOST = "Home Assistant знову перестав відповідати посеред перевірки: порівняння не завершено."
OUTAGE_SEC = 600         # довша перерва — це збій живлення чи холодний старт, а не перезапуск
INTERRUPTED_NOT_SENT = "Ядро перезапустилось до дії: команду не надіслано. Запустіть прогін ще раз."
INTERRUPTED_UNKNOWN = "Ядро перезапустилось під час прогону. Дію Home Assistant міг завершити сам — перевірте стан."
INTERRUPTED_PC = "Ядро перезапустилось під час прогону. Плановий перезапуск комп'ютера міг запуститись — перевірте."
PC_DONE = "Комп'ютер перезапустився."
UNSURE = " (чи дійшла команда до Home Assistant — невідомо)"
STEP_TITLES = {"snapshot": "Знімок стану до", "check": "Перевірка конфігурації", "quiet": "Вікно тиші",
               "act": "Дія", "wait": "Очікування", "settle": "Стабілізація", "compare": "Порівняння «до» й «після»"}


class _Stop(Exception):
    """Умова очікування каже: далі чекати марно."""

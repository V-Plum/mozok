"""Загальний вартовий (AH-159): набір функцій, яких чекає двигун. Дім може дати власний (extensions.watch).

Нічого не знає про конкретний дім: лише Home Assistant через home.link, цей комп'ютер і Telegram із
налаштувань застосунку. Специфічні перевірки додають плагіни.
"""
from __future__ import annotations
import datetime
import json
import shutil
import socket
import time

from . import paths
from .home import BLOCKED, REFUSED, TokenRefused, link

CFG: dict = {}
HOLD_PREFIXES = ("integration:", "ha:")
TELEGRAM_PREFIXES: tuple = ()
QUIET_FILE = paths.STATE / "quiet.json"
DISK_FREE_GB, BACKUP_MAX_H = 5, 24 * 8
telegram = None                # TelegramSettings — ставить ядро


# ---- вікно тиші ----
def set_quiet(which: str, until: float) -> None:
    try:
        d = json.loads(QUIET_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d["self_until" if which == "self" else "ha_until"] = until
    QUIET_FILE.parent.mkdir(parents=True, exist_ok=True)
    QUIET_FILE.write_text(json.dumps(d), encoding="utf-8")


def in_maintenance(key: str) -> bool:
    try:
        return float(json.loads(QUIET_FILE.read_text(encoding="utf-8")).get(key) or 0) > time.time()
    except (OSError, ValueError, TypeError, AttributeError):
        return False


# ---- те, що викликає двигун ----
_refused = ""                            # HA живий, але вхід Mozok відкинув: пояснення для людини


def login_refused() -> str:
    return _refused


def check_ha_reachable(tries: int = 6, pause: float = 30) -> bool:
    """Терпимо близько 3 хвилин: звичайний перезапуск Home Assistant — не новина. Відмова у вході — відповідь, її не
    перечікуємо: повтори лише додавали б невдалих входів у журнал Home Assistant."""
    global _refused
    _refused = ""
    for i in range(tries):
        try:
            link.request("GET", "/api/", timeout=10)
            return True
        except TokenRefused as e:
            _refused = str(e)
            return False
        except Exception as e:           # noqa: BLE001
            if getattr(e, "code", None) in (401, 403):
                _refused = REFUSED if e.code == 401 else BLOCKED
                return False
            if i < tries - 1:
                time.sleep(pause)
    return False


def write_heartbeat() -> None:
    """Серцебиття в HA веде MQTT-адаптер; помічника-годинника в чужому домі не вимагаємо."""


def _ha_state(entity: str):
    try:
        return next((s["state"] for s in link.states() if s["entity_id"] == entity), None)
    except Exception:                    # noqa: BLE001
        return None


def has_channel() -> bool:
    """Чи є куди надіслати сповіщення просто зараз (без Telegram — лише Home Assistant, і він має відповідати)."""
    if telegram is not None and telegram.creds()[2] != "none":
        return True
    try:
        return link.configured() and bool(link.request("GET", "/api/", timeout=5))
    except Exception:                    # noqa: BLE001
        return False


def telegram_direct(text: str) -> None:
    if telegram is not None and telegram.creds()[2] != "none":
        telegram.send(text)


def ha_notify(text: str, critical: bool = False) -> None:
    """Telegram, якщо його налаштовано; інакше — сповіщення всередині самого Home Assistant."""
    if telegram is not None and telegram.creds()[2] != "none":
        telegram.send(text)
        return
    link.request("POST", "/api/services/persistent_notification/create", {"title": "Mozok", "message": text})


# ---- перевірки ----
def get_config_entry_failures() -> list:
    out = []
    for e in link.request("GET", "/api/config/config_entries/entry", timeout=30):
        if e.get("state") in ("setup_error", "setup_retry", "migration_error") and not e.get("disabled_by"):
            why = f": {e['reason']}" if e.get("reason") else ""
            out.append((f"integration:{e['entry_id']}", f"Інтеграція «{e['title']}» ({e['domain']}) не працює{why}"))
    return out


def check_ha_backup() -> list:
    """Вбудовані резервні копії Home Assistant. Немає сенсора — копій за розкладом не налаштовано."""
    s = _ha_state("sensor.backup_last_successful_automatic_backup")
    if s in (None, "unavailable"):
        return []
    if s == "unknown":
        return [("ha_backup:never", "Home Assistant ще не зробив жодної автоматичної резервної копії")]
    age = (time.time() - datetime.datetime.fromisoformat(s).timestamp()) / 3600
    return [("ha_backup:old", f"Остання автоматична копія Home Assistant зроблена {round(age / 24)} дн. тому")] if age > BACKUP_MAX_H else []


def check_pc_disk() -> list:
    d = shutil.disk_usage(paths.DATA.anchor or "/")
    free = d.free / 2**30
    return [("pcdisk:low", f"На диску {paths.DATA.drive or '/'} лишилось {free:.1f} ГБ")] if free < DISK_FREE_GB else []


def check_internet() -> list:
    for host in ("1.1.1.1", "8.8.8.8"):
        try:
            socket.create_connection((host, 53), timeout=4).close()
            return []
        except OSError:
            continue
    return [("net:internet", "Немає зв'язку з інтернетом")]


def register(reg, free: bool = False) -> None:
    """free — лише ті перевірки, чиї назви й ключі ще ніхто не зайняв (поруч із частиною плагіна, що не завантажився)."""
    from .checks import Check
    simple = lambda fn: (lambda _wd, _mem, _auth: fn())
    for a in (
        ("integrations", "Інтеграції Home Assistant", "ha", ("integration:",), "Усі інтеграції завантажено",
         simple(get_config_entry_failures), "Інтеграції у стані setup_retry / setup_error, крім свідомо вимкнених."),
        ("ha_backup", "Резервні копії Home Assistant", "backups", ("ha_backup:",), "Копії Home Assistant свіжі",
         simple(check_ha_backup), "Автоматичні копії самого Home Assistant: чи була вдала за останні 8 днів."),
        ("internet", "Інтернет", "network", ("net:internet",), "Зв'язок з інтернетом є", simple(check_internet)),
        ("pc_disk", "Місце на диску", "pc", ("pcdisk:",), "На диску досить місця", simple(check_pc_disk)),
    ):
        c = Check(*a)
        if not free or not any(o.id == c.id or p.startswith(q) or q.startswith(p) for o in reg.all() for p in c.prefixes for q in o.prefixes):
            reg.register(c)

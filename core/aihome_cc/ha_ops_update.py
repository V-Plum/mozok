"""Команда «встановити оновлення»: рівно ту версію, на яку погодилась людина (AH-340).

Між планом і командою минає час (знімок стану, вікно тиші), і за цей час могла вийти новіша версія. Сутність, що вміє
ставити названу версію, дістає її прямо в команді; для решти — перечитуємо й за будь-якої різниці не ставимо.
"""
from __future__ import annotations

from .ha_ops_base import OpsNotSent, OpsUnknown, _Stop

F_VERSION = 2            # UpdateEntityFeature.SPECIFIC_VERSION
STALE_SEC = 180          # стільки HA живий і нічого не ставить, а версія не та — далі чекати марно


def body(ha, plan: dict) -> dict:
    """Тіло виклику update.install. OpsNotSent — стан уже не той, на який погодились, або його не прочитати."""
    try:
        st = ha.get("/api/states/" + plan["entity"], 15)
        state, a = st.get("state"), st.get("attributes") or {}
        installed, latest, busy = a.get("installed_version"), a.get("latest_version"), a.get("in_progress")
        feats = a.get("supported_features")
    except Exception:                    # noqa: BLE001 — не знаємо, що поставиться: не ставимо
        raise OpsNotSent("Оновлення не розпочато: не вдалося перевірити версію перед встановленням, Home Assistant не відповів.") from None
    if state in (None, "unavailable", "unknown") or not installed or not plan.get("to"):
        raise OpsNotSent("Оновлення не розпочато: Home Assistant зараз не каже, яка версія встановлена й доступна.")
    if busy:
        raise OpsNotSent("Оновлення не розпочато: його вже встановлює хтось інший.")
    if installed != plan.get("from"):
        raise OpsNotSent(f"Оновлення не розпочато: встановлена версія вже {installed}, а була {plan.get('from')}.")
    if state != "on":
        raise OpsNotSent("Оновлення не розпочато: Home Assistant його більше не пропонує.")
    out = {"entity_id": plan["entity"]}
    if isinstance(feats, int) and feats & F_VERSION:
        out["version"] = plan["to"]
    elif latest != plan["to"]:
        raise OpsNotSent(f"Оновлення не розпочато: погоджено версію {plan['to']}, а Home Assistant тепер пропонує {latest}. Запустіть оновлення ще раз.")
    if plan["backup"]:
        out["backup"] = True
    return out


def arrived(plan: dict, attrs: dict, waited: float) -> bool:
    """Чи стала погоджена версія; _Stop і OpsUnknown — далі чекати марно."""
    installed = attrs.get("installed_version")
    if attrs.get("in_progress") or not installed:
        return False
    if installed == plan["to"]:
        return True
    if waited <= STALE_SEC:
        return False
    if installed == plan.get("from"):
        raise _Stop(f"Оновлення не встановилось: версія лишилась {installed}.")
    raise OpsUnknown(f"Встановилась інша версія: погоджено {plan['to']}, а стоїть {installed}. Вирішіть, чи лишати її.")

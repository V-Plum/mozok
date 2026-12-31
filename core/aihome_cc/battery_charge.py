"""Вбудовані акумулятори (AH-327): пристрій, який заряджають, а не міняють у ньому батарейки.

Вирішує людина позначкою «Потрібно зарядити»; доки вона нічого не вибрала, досить того, що вже сказано словами: «Заряджається
від USB» у полі типу або «Rechargeable» від інтеграції Battery Notes. Сам запис лишається: знята позначка повертає його в поле.

Зарядка — не заміна: рівень росте годинами або, від сонячної панелі, днями, і добова статистика стрибка може не показати.
Тому шукаємо не стрибок, а підйом на RISE від найнижчого рівня за останні SPAN днів; датою вважаємо день, коли він скінчився.
"""
from __future__ import annotations
import re
import statistics

from .battery_forecast import forecast

RISE = 15                         # на стільки % піднявся рівень — заряджали; менше буває й від тепла
SPAN = 14                         # днів: повільніший підйом — це погода, а не зарядка
DROP = 3                          # на стільки % рівень упав — зарядка скінчилась
_SAYS = re.compile(r"заря[дж]|акумулятор|\busb\b|recharg|built-?in", re.I)
_CELL = re.compile(r"\b[aа]{2,4}\b|\b[cl]r\s?-?\d|\b\d{5}\b", re.I)      # «2×AA акумулятори» виймають, і тип потрібен далі


def says(text: str) -> bool:
    """Чи сказано словами, що пристрій заряджають."""
    return bool(_SAYS.search(text or "")) and not _CELL.search(text)


def last_charge(days: list[tuple[float, float]]) -> float | None:
    """Доба, коли скінчилась остання зарядка."""
    raw = [x[1] for x in days]
    level = [statistics.median(raw[i - 1:i + 2]) if 0 < i < len(raw) - 1 else raw[i] for i in range(len(raw))]      # один хибний замір — не зарядка
    found, start, peak = None, 0, None
    for i, (day, _) in enumerate(days):
        if peak is None:
            lowest = min(level[j] for j in range(start, i + 1) if days[j][0] >= day - SPAN)
            if level[i] - lowest >= RISE:
                peak = i
        elif level[i] > level[peak] + 1:
            peak = i
        elif level[i] <= level[peak] - DROP:
            found, start, peak = days[peak][0], i, None
    return found if peak is None else days[peak][0]


def charge_forecast(days: list[tuple[float, float]], today: float, level: float | None = None) -> dict:
    """Те саме, що forecast, але від останньої зарядки; replaced — коли заряджено."""
    seen = days
    if days and level is not None and days[-1][0] >= today - 7:      # щойно заряджено: добова статистика цього ще не бачить
        seen = [x for x in days if int(x[0]) < int(today)] + [(today, level)]
    at = last_charge(seen)
    out = forecast(days if at is None else [x for x in days if x[0] >= at], today, level)
    return dict(out, replaced=at, charged=False, dead=bool(days) and max(x[1] for x in days) <= 0)

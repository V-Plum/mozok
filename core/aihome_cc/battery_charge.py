"""Вбудовані акумулятори (AH-327): пристрій, який заряджають, а не міняють у ньому батарейки.

Вирішує людина позначкою «Потрібно зарядити»; доки вона нічого не вибрала, досить того, що вже сказано словами: «Заряджається
від USB» у полі типу або «Rechargeable» від інтеграції Battery Notes. Сам запис лишається: знята позначка повертає його в поле.

Зарядка — не заміна: рівень росте годинами або, від сонячної панелі, днями, і добова статистика стрибка може не показати.
Тому шукаємо не стрибок, а підйом більш як на RISE від найнижчого рівня за останні SPAN днів; датою вважаємо день, коли він
скінчився. Межа навмисно вища за коливання від тепла й за один крок грубого датчика (по 20 %): дрібне підзаряджання дати не міняє.
Пристрій, який заряджають раз на кілька днів, а людина про це не казала (пилосос на базі), у картці не з'являється, як і раніше.
"""
from __future__ import annotations
import re
import statistics

from .battery_forecast import forecast

RISE = 20                         # більш як на стільки % піднявся рівень — заряджали
SPAN = 14                         # днів: повільніший підйом — це погода, а не зарядка
DROP = 3                          # на стільки % рівень упав — зарядка скінчилась
STEP = 3                          # днів без помітного росту — теж скінчилась: далі це вже тепло
_SAYS = re.compile(r"заря[дж]|акумулятор|\busb\b|recharg|built-?in", re.I)
_NOT = re.compile(r"\b(?:не|not|non)[\s-]+(?:заря|recharg)", re.I)
# «2xAA акумулятори» виймають, і тип потрібен далі. Перед пошуком цифри відділено від літер, а знак множення прибрано.
_COUNT, _EDGE = re.compile(r"^\s*\d{1,2}\s*[x×х*]", re.I), re.compile(r"(?<=\d)[x×х*]?(?=[^\W\d])|(?<=[aа])[x×х*](?=\d)|(?<=[^\W\d])(?=\d)", re.I)
_CELL = re.compile(r"\b[aа]{2,4}\b|\b(?:cr|lr|sr|lir)\b|\b(?:18650|21700|26650|16340|14500)\b|\b9 v\b|\d [cdс]\b", re.I)


def says(text: str) -> bool:
    """Чи сказано словами, що пристрій заряджають."""
    text = text or ""
    return bool(_SAYS.search(text)) and not _NOT.search(text) and not _COUNT.search(text) and not _CELL.search(_EDGE.sub(" ", text))


def last_charge(days: list[tuple[float, float]]) -> float | None:
    """Доба, коли скінчилась остання зарядка."""
    raw = [x[1] for x in days]
    level = [statistics.median(raw[i - 1:i + 2]) if 0 < i < len(raw) - 1 else raw[i] for i in range(len(raw))]      # один хибний замір — не зарядка
    found, start, peak, top, lowest = None, 0, None, 0.0, 0.0

    def end() -> float:
        """Добове середнє дня зарядки — мішане, повний рівень видно аж завтра: дата — день, коли ріст почався й скінчився."""
        quick = peak >= start + 2 and level[peak - 2] - lowest < DROP <= level[peak - 1] - level[peak - 2] and days[peak][0] - days[peak - 1][0] < 2
        return days[peak - 1 if quick else peak][0]
    for i, (day, _) in enumerate(days):
        if peak is not None and day - days[peak][0] > STEP:      # не росте: зарядка скінчилась, наступну шукаємо вже від цього рівня
            found, start, peak = end(), peak, None
        if peak is None:
            lowest = min(level[j] for j in range(start, i + 1) if days[j][0] >= day - SPAN or j == i - 1)      # i - 1: до перерви в статистиці
            if level[i] - lowest > RISE:
                peak, top = i, level[i]
        elif level[i] > level[peak] + 1:
            peak, top = i, level[i]
        elif level[i] <= top - DROP:
            found, start, peak = end(), i, None
        else:
            top = max(top, level[i])
    return found if peak is None else end()


def charge_forecast(days: list[tuple[float, float]], today: float, level: float | None = None) -> dict:
    """Те саме, що forecast, але від останньої зарядки; replaced — коли заряджено."""
    seen = days
    if days and level is not None and days[-1][0] >= today - 7:      # щойно заряджено: добова статистика цього ще не бачить
        seen = [x for x in days if int(x[0]) < int(today)] + [(today, level)]
    at = last_charge(seen)
    out = forecast(days if at is None else [x for x in days if x[0] >= at], today, level)
    return dict(out, replaced=at, charged=False, dead=bool(days) and max(x[1] for x in days) <= 0)

"""Прогноз батарейки з добової статистики рівня: коли замінено, через скільки днів сяде (AH-208).

Прогноз чесний у своїх межах: розряд рахується від останньої заміни за останні WINDOW днів, і лише коли він помітний.
На річній історії справжнього дому (17 замін) датчики з плавним розрядом за місяць до кінця давали похибку до третини
строку; батарейка, що тримає 100 % і гасне за день, прогнозу не має — вікно так і каже, а не вигадує дату.
"""
from __future__ import annotations
import statistics

EMPTY, FAR_DAYS = 10, 120
WINDOW = 60                       # днів
RECENT = 14                       # днів: розряд, що пришвидшився, видно на них, а не на WINDOW
REPLACED = 25                     # стрибок рівня вгору, який означає нову батарейку
CHARGED = 4                       # стільки стрибків за WINDOW — це акумулятор, який заряджають, а не батарейка


def _jumps(days: list[tuple[float, float]]) -> list[int]:
    """Місця, де рівень піднявся й лишився вищим: порівнюємо по три доби, щоб один хибний замір не рахувався заміною."""
    out: list[int] = []
    for i in range(1, len(days)):
        before, after = [x[1] for x in days[max(0, i - 3):i]], [x[1] for x in days[i:i + 3]]
        if statistics.median(after) - statistics.median(before) >= REPLACED and (not out or days[i][0] - days[out[-1]][0] > 5):
            out.append(max(range(i, min(i + 3, len(days))), key=lambda j: days[j][1] - days[j - 1][1]))      # медіана спрацьовує на добу раніше за сам стрибок
    return out


def forecast(days: list[tuple[float, float]], today: float, level: float | None = None) -> dict:
    """days — [(номер доби, середній рівень)] від найстарішої. → {days: через скільки сяде | None, replaced: доба заміни | None,
    charged: це акумулятор, dead: рівень ніколи не був вищим за 0 (датчик його не міряє)}."""
    out = {"days": None, "replaced": None, "charged": False, "dead": bool(days) and max(x[1] for x in days) <= 0}
    jumps = _jumps(days)
    if sum(days[i][0] >= today - WINDOW for i in jumps) >= CHARGED:
        return dict(out, charged=True)
    if days and days[-1][0] >= today - 7 and level is not None and level - statistics.median(x[1] for x in days[-3:]) >= REPLACED:
        return dict(out, replaced=today)          # щойно замінено: добова статистика цього ще не бачить
    if jumps:
        out["replaced"], days = days[jumps[-1]][0], days[jumps[-1]:]
    near = [x for x in days if x[0] >= today - WINDOW]
    if len(near) < 14 or near[-1][0] < today - 7:
        return out
    def fall(rows, apart, least):
        """Нахил, %/добу, або 0, коли розряд за ці дні непомітний."""
        slopes = [(b[1] - a[1]) / (b[0] - a[0]) for i, a in enumerate(rows) for b in rows[i + 1:] if b[0] - a[0] >= apart]
        slope = statistics.median(slopes) if slopes else 0.0
        drop = statistics.median(x[1] for x in rows[:3]) - statistics.median(x[1] for x in rows[-3:])
        return slope if drop >= least and slope <= -0.05 else 0.0
    last = statistics.median(x[1] for x in near[-3:])
    recent = [x for x in near if x[0] >= today - RECENT]
    drops = [a[1] - b[1] for a, b in zip(recent, recent[1:]) if a[1] - b[1] > 0.3]
    slope = fall(near, 7, 5)
    if len(drops) >= 3 and max(drops) <= sum(drops) / 2:      # наприкінці розряд пришвидшується; одна сходинка датчика — ще не розряд
        slope = min(slope, fall(recent, 4, 10))
    if not slope:
        return out                               # розряд непомітний: дати не вигадуємо
    left = ((last if level is None else level) - EMPTY) / -slope
    return dict(out, days=max(0, round(left))) if left <= FAR_DAYS else out

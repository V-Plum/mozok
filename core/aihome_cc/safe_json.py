"""JSON, який написав агент (AH-321): прочитати так, щоб прочитане можна було зберегти й показати.

Звичайний json.loads пропускає те, на чому далі падає хтось інший: NaN і нескінченність (браузер такої відповіді не
розбере), половину емоджі (не записати в UTF-8), вкладеність у тисячі рівнів.
"""
from __future__ import annotations
import json
import math

DEEP = 100


def _finite(text: str) -> float:
    v = float(text)
    if not math.isfinite(v):
        raise ValueError("число поза межами")
    return v


def _refuse(name: str):
    raise ValueError(f"{name} — не число")


def loads(text: str | bytes):
    """Як json.loads, але неприйнятне — ValueError, а половини емоджі замінено знаком питання."""
    try:
        got = json.loads(text, parse_constant=_refuse, parse_float=_finite)
        if _depth(got) > DEEP:
            raise ValueError("завелика вкладеність")
    except RecursionError:
        raise ValueError("завелика вкладеність") from None
    esc = b"\\ud" if isinstance(text, (bytes, bytearray)) else "\\ud"
    if esc in text.lower():
        got = json.loads(json.dumps(got, ensure_ascii=False).encode("utf-8", "replace"))
    return got


def _depth(v) -> int:
    n, level = 0, [v]
    while level and n <= DEEP:
        level = [x for one in level if isinstance(one, (dict, list)) for x in (one.values() if isinstance(one, dict) else one) if isinstance(x, (dict, list))]
        n += 1
    return n


def _scrub(v):
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, dict):
        return {k: _scrub(x) for k, x in v.items()}
    return [_scrub(x) for x in v] if isinstance(v, (list, tuple)) else v


def dumps(content) -> bytes:
    """Відповідь для сторінки. Одне негодяще значення не має ламати її всю: число без значення стає порожнім."""
    try:
        return json.dumps(content, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except ValueError:                        # UnicodeEncodeError — теж ValueError
        return json.dumps(_scrub(content), ensure_ascii=False, allow_nan=False).encode("utf-8", "replace")

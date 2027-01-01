"""Текст для Telegram: нічого прихованого, ім'я — одним рядком, довжина — у знаках Telegram (винесено з tg_approve.py, AH-305)."""
from __future__ import annotations
import unicodedata

# Літери й знаки, які виглядають порожнім місцем, хоч за класом Unicode — звичайні.
_BLANK = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, *range(0x180B, 0x1810), *range(0xFE00, 0xFE0F), 0x1D159, *range(0xE0100, 0xE01F0)}


def visible(s) -> str:
    """Знаки, яких людина не побачить (керівні, перемикачі напряму письма, «порожні» літери), показуємо: сховати в запиті нічого не можна."""
    return "".join(c if c == "\n" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") and ord(c) not in _BLANK else "�" for c in str(s or ""))


def line(s) -> str:
    """Один рядок: ім'я чи назва з розривами рядків удавала б окремий розділ повідомлення."""
    return " ".join(str(s or "").split())


def units(s: str) -> int:
    return len(s.encode("utf-16-le", "replace")) // 2


def cut(s: str, n: int) -> str:
    """Не довше за n знаків Telegram; обрізане — з «…»."""
    if units(s) <= n:
        return s
    return s.encode("utf-16-le", "replace")[:(n - 1) * 2].decode("utf-16-le", "ignore") + "…"

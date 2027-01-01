"""Текст, який Mozok набирає в термінал сесії (AH-340): жодних керівних знаків і нічого, чого власник не побачить у запиті."""
from __future__ import annotations
import unicodedata

_JOINER = "\u200d"            # склеює емодзі; решта невидимих знаків — зайві
_HIDDEN = {*range(0xFE00, 0xFE0E), *range(0xE0100, 0xE01F0)}      # варіанти накреслення, якими можна сховати текст


def one_line(text: str) -> str:
    """Один рядок. Коди C0 і C1, перемикачі напряму письма, невидимі знаки й розриви рядків — пробілом."""
    bad = ("Cc", "Cf", "Cs", "Co", "Zl", "Zp")
    return "".join(" " if c != _JOINER and unicodedata.category(c) in bad or ord(c) in _HIDDEN else c for c in text).strip()

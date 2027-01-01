"""Текст, який Mozok набирає в термінал сесії (AH-340): жодних керівних знаків і нічого, чого власник не побачить у запиті."""
from __future__ import annotations
import unicodedata

from .tg_text import visible

_JOINER, _STYLE = "\u200d", "\ufe0f"      # склеюють і розфарбовують емодзі; деінде ними можна записати прихований текст


def _emoji(c: str) -> bool:
    return bool(c) and (unicodedata.category(c) in ("So", "Sm") or "\U0001f3fb" <= c <= "\U0001f3ff")


def one_line(text: str) -> str:
    """Один рядок. Керівні коди, перемикачі напряму письма, невидимі знаки, розриви рядків і довгі пропуски — одним пробілом."""
    out = []
    for k, c in enumerate(text):
        back = out[-2] if len(out) > 1 and out[-1] == _STYLE else out[-1] if out else ""
        fine = _emoji(back) and (c == _STYLE and out[-1] != _STYLE or c == _JOINER and _emoji(text[k + 1:k + 2]))
        out.append(c if fine or c not in (_JOINER, _STYLE) and visible(c) == c and unicodedata.category(c) != "Cn" else " ")
    return " ".join("".join(out).split())

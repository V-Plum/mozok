"""Відповідь служби агентів за формою (AH-329): знайомі поля знайомих видів, решти немає. Писали її чужі руки."""
from __future__ import annotations
from typing import Callable

from .. import i18n
from .place import _words

ODD = "Служба агентів відповіла не те."
Shape = dict[str, Callable]


def text(n: int):
    return lambda v: v[:n] if isinstance(v, str) else ""


def line(n: int):
    return lambda v: " ".join("".join(c if c.isprintable() else " " for c in v[:n]).split()) if isinstance(v, str) else ""


def lines(n: int, wide: int):
    return lambda v: [line(wide)(x) for x in v[:n] if isinstance(x, str)] if isinstance(v, list) else []


def one_of(*known: str):
    return lambda v: v if isinstance(v, str) and v in known else ""


def maybe(f):
    return lambda v: f(v) if isinstance(v, str) else None


def number(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 4e9 else 0


def flag(v) -> bool:
    return v is True


def row(v, shape: Shape) -> dict | None:
    return {k: f(v.get(k)) for k, f in shape.items()} if isinstance(v, dict) else None


def rows(v, shape: Shape, most: int) -> list[dict]:
    return [r for x in v[:most] if (r := row(x, shape)) is not None] if isinstance(v, list) else []


def known(said) -> str:
    """Пояснення, яке дав той бік: своїми словами Mozok говорить лише те, що він справді вміє сказати."""
    return said if isinstance(said, str) and said in i18n.EN else ""


def quoted(said) -> str:
    """Те саме, але чужі слова теж показуємо — як чужі."""
    return known(said) or (f"Агенти відповіли: «{w}»" if (w := _words(said)) else ODD)

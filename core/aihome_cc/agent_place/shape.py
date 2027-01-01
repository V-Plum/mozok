"""Відповідь служби агентів за формою (AH-329): знайомі поля знайомих видів, решти немає. Писали її чужі руки."""
from __future__ import annotations
from typing import Callable

ODD = "Служба агентів відповіла не те."
Shape = dict[str, Callable]


def text(n: int):
    return lambda v: v[:n] if isinstance(v, str) else ""


def _seen(c: str) -> bool:
    return c.isprintable() or c in "\u200d\u00a0"      # з'єднувач емодзі й нерозривний пробіл


def line(n: int):
    """Один рядок для показу: без керівних знаків і знаків напрямку тексту."""
    return lambda v: "".join(c if _seen(c) else " " for c in v[:n]).strip() if isinstance(v, str) else ""


def exact(n: int):
    """Назва, за якою потім питатимуть: або дослівно, або ніяк."""
    return lambda v: v if isinstance(v, str) and len(v) <= n and all(map(_seen, v)) else ""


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

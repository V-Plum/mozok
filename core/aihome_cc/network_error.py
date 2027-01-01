"""Відмова мережевої частини: текст для людини й агента."""
from __future__ import annotations



class NetError(Exception):
    """Відмова з текстом для людини й агента."""


def _no(text: str):
    raise NetError(text)

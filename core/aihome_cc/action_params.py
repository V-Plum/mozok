"""Які параметри приймає дія реєстру (AH-340): опис поруч із дією, а не здогад усередині неї.

Без опису функція дії сама вирішувала, що робити з чужим значенням, і `bool("false")` ставало «так». Тепер дія каже, що
приймає: {"even_if_busy": "boolean?"} («?» — необов'язковий), {} — нічого. Решту ядро відхиляє ще до запиту власникові.
None — дія зі старого плагіна, який про параметри не сказав: приймається все, як і раніше.
"""
from __future__ import annotations

KINDS = {"string": lambda v: isinstance(v, str),
         "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
         "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
         "boolean": lambda v: isinstance(v, bool),
         "object": lambda v: isinstance(v, dict),
         "array": lambda v: isinstance(v, list),
         "null": lambda v: v is None}


def check_spec(spec) -> None:
    """Опис із помилкою — помилка плагіна: краще не завантажити його, ніж пропускати все."""
    if spec is None:
        return
    if not isinstance(spec, dict):
        raise ValueError("опис параметрів дії: потрібен словник «назва: вид»")
    for name, kind in spec.items():
        if not isinstance(name, str) or not isinstance(kind, str) or not all(k in KINDS for k in kind.removesuffix("?").split("|")):
            raise ValueError(f"опис параметра «{name}»: вид — {', '.join(KINDS)}, через «|», і «?» наприкінці, якщо він необов'язковий")


def problem(spec: dict | None, params: dict) -> str:
    """Чому дія цих параметрів не прийме; порожньо — прийме."""
    if not isinstance(params, dict):
        return "Параметри дії: потрібен об'єкт."
    if spec is None:
        return ""
    extra = [str(k)[:60] for k in params if k not in spec]
    if extra:
        return "Дія не має параметрів: " + ", ".join(sorted(extra)[:10]) + "."
    for name, kind in spec.items():
        if name not in params:
            if not kind.endswith("?"):
                return f"Параметр «{name}» обов'язковий."
        elif not any(KINDS[k](params[name]) for k in kind.removesuffix("?").split("|")):
            return f"Параметр «{name}»: потрібно {kind.removesuffix('?')}."
    return ""

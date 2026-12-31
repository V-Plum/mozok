"""Секрети, на які config.yaml посилається іменем (наприклад, mqtt.password_secret).

ПРАВИЛО БЕЗПЕКИ: секрети НІКОЛИ не потрапляють у телеметрію/логи/API-відповіді.
Цей модуль лише читає їх для внутрішнього вжитку двигунів/адаптерів.

Джерела: плагін дому (extensions.secrets), далі secrets.local.yaml у теці даних.
"""
from __future__ import annotations
import yaml

from . import paths
from .extensions import ext

_LOCAL = paths.SECRETS   # локальні секрети ядра, поза git


def get(ref: str) -> str | None:
    """Секрет за іменем або None (адаптер, якому він потрібен, лишиться вимкненим)."""
    given = ext.secret(ref)
    if given:
        return given
    try:
        data = yaml.safe_load(_LOCAL.read_text(encoding="utf-8")) or {}
        v = data.get(ref)
        return str(v) if v is not None else None
    except Exception:
        return None

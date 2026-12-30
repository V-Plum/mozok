"""Централізоване завантаження секретів із НАЯВНИХ джерел проєкту.

ПРАВИЛО БЕЗПЕКИ: секрети НІКОЛИ не потрапляють у телеметрію/логи/API-відповіді.
Цей модуль лише читає їх для внутрішнього вжитку двигунів/адаптерів.

Джерела (тека дому, якщо вона є):
  - HA long-lived token   ->  ha_agent\\credentials.txt (рядок 'eyJ…')
  - Telegram bot/chat     ->  watchdog\\config.json
  - MQTT-пароль ядра      ->  control-center\\secrets.local.yaml (gitignored),
                              ключ = mqtt.password_secret з config.yaml
"""
from __future__ import annotations
import json
import pathlib
import re
import yaml

from . import paths

_HA_CRED = paths.house("ha_agent", "credentials.txt")
_WD_CFG = paths.house("watchdog", "config.json")
_LOCAL = paths.SECRETS   # локальні секрети ядра, поза git


def ha_token() -> str | None:
    try:
        txt = _HA_CRED.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"(eyJ[A-Za-z0-9_\-.]+)", txt)
        return m.group(1) if m else None
    except Exception:
        return None


def telegram() -> tuple[str | None, str | None]:
    """(bot_token, chat_id) з watchdog/config.json (переюз каналу вартового)."""
    try:
        cfg = json.loads(_WD_CFG.read_text(encoding="utf-8"))
        return cfg.get("telegram_bot_token"), str(cfg.get("telegram_chat_id") or "") or None
    except Exception:
        return None, None


def ha_user() -> tuple[str | None, str | None]:
    """(логін, пароль) користувача HA для агента з ha_agent\\credentials.txt.

    Пароль лишається В МЕЖАХ санкціонованого сховища ha_agent\\ — сюди він
    читається лише для аутентифікації (MQTT), нікуди не копіюється (правило №6).
    """
    try:
        txt = _HA_CRED.read_text(encoding="utf-8", errors="ignore")
        login = re.search(r"Логін:\s*(\S+)", txt)
        pw = re.search(r"Пароль:\s*(.+)", txt)
        return (login.group(1) if login else None,
                pw.group(1).strip() if pw else None)
    except Exception:
        return None, None


def get(ref: str) -> str | None:
    """Секрет за ключем-посиланням.

    Спец-реф 'ha_agent' -> пароль користувача HA для агента (читається живцем із
    ha_agent\\credentials.txt, не копіюється в жоден файл ядра).
    Інакше — ключ із secrets.local.yaml (gitignored), напр. виділений MQTT-пароль:
        mqtt_cc: "пароль"
    Якщо джерела нема — None (адаптер лишиться вимкненим).
    """
    if ref == "ha_agent":
        return ha_user()[1]
    try:
        data = yaml.safe_load(_LOCAL.read_text(encoding="utf-8")) or {}
        v = data.get(ref)
        return str(v) if v is not None else None
    except Exception:
        return None

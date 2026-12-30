"""Де що лежить (AH-159): код ядра, дані цього встановлення, тека дому.

  CODE   — тека з пакетом aihome_cc: репозиторій або ресурси встановленого застосунку. Сюди ядро не пише.
  DATA   — config.yaml, jobs.yaml, state\\, logs\\, plugins\\, secrets.local.yaml цього встановлення:
           змінна MOZOK_DATA, інакше %LOCALAPPDATA%\\MozokData.
  HOUSE  — необов'язкова тека з власними скриптами й моделлю дому (config.yaml → house.root або MOZOK_HOUSE).
           Немає — двигуни й сторінки, що на неї спираються, не вмикаються.

MOZOK_DATA виставляється і для дочірніх процесів: хост терміналів, рядок стану агентів і завдання мають
бачити ту саму теку. Тести задають СВОЮ теку до першого імпорту (tests/_env.py).
"""
from __future__ import annotations
import os
import pathlib

import yaml

CODE = pathlib.Path(__file__).resolve().parents[1]


def _data() -> pathlib.Path:
    p = os.environ.get("MOZOK_DATA", "").strip()
    if p:
        return pathlib.Path(p).resolve()
    return pathlib.Path(os.environ.get("LOCALAPPDATA") or pathlib.Path.home()) / "MozokData"


def _house(config: pathlib.Path) -> pathlib.Path | None:
    p = os.environ.get("MOZOK_HOUSE")
    if p is None:
        try:
            p = ((yaml.safe_load(config.read_text(encoding="utf-8")) or {}).get("house") or {}).get("root")
        except (OSError, yaml.YAMLError, AttributeError):
            p = None
    return pathlib.Path(p) if p and pathlib.Path(p).is_dir() else None


DATA = _data()
os.environ["MOZOK_DATA"] = str(DATA)
STATE, LOGS, PLUGINS = DATA / "state", DATA / "logs", DATA / "plugins"
CONFIG, JOBS, SECRETS = DATA / "config.yaml", DATA / "jobs.yaml", DATA / "secrets.local.yaml"
HOUSE = _house(CONFIG)


def ensure() -> None:
    """Теки даних на чистому комп'ютері."""
    for d in (DATA, STATE, LOGS, PLUGINS):
        d.mkdir(parents=True, exist_ok=True)


def house(*parts: str) -> pathlib.Path:
    """Шлях у теці дому. Без неї — шлях, якого не існує (перевірки на наявність просто скажуть «немає»)."""
    return (HOUSE or DATA / "house").joinpath(*parts)

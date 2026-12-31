"""Слід повернення до попередньої версії (AH-280).

Оболонка, повертаючи попередню версію після оновлення, з яким ядро не запускалось, лишає в теці стану запис
`shell_update.json` з позначкою `tell`. Ядро, яке після цього запустилось, один раз пише про це в журнал і
знімає позначку. Самого повернення ядро не робить і не вирішує: файл для нього — лише нотатка.
"""
from __future__ import annotations
import json
import pathlib
import re

from . import paths

FILE = paths.STATE / "shell_update.json"
_VERSION = re.compile(r"^\d{1,6}\.\d{1,6}\.\d{1,6}$")


def note(journal, log, path: pathlib.Path | None = None, version: str | None = None) -> bool:
    """Записати в журнал, що версію повернуто, — раз. True, якщо запис зроблено."""
    path = path or FILE
    try:
        m = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(m, dict) or m.get("tell") is not True or m.get("rolled") is not True:
        return False
    bad, back = m.get("from"), m.get("to")
    if not (isinstance(bad, str) and isinstance(back, str) and _VERSION.match(bad) and _VERSION.match(back)):
        return False                    # версії йдуть у текст журналу: нічого, крім цифр і крапок
    if version is None:
        from . import __version__ as version
    if back != version:                 # запис каже «повернуто», а працює інша версія: інсталятор нічого не встановив —
        return False                    # у журнал не пишемо й позначку лишаємо, доки повернення справді не відбудеться
    try:                                # оболонка могла щойно дописати файл (підтвердження запуску): правимо свіжий
        m = {**json.loads(path.read_text(encoding="utf-8")), "tell": False}
    except (OSError, ValueError, TypeError):
        return False
    try:                                # спершу знімаємо позначку: рядок у журналі не має повторюватись щозапуску
        tmp = path.with_name(path.name + ".core.tmp")
        tmp.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError as e:
        log.warning("повернення версії: позначку не знято (%r) — у журнал не пишу, щоб не повторюватись", e)
        return False
    journal.add("оболонка", "update.rollback", True,
                f"Повернуто версію {back}: після оновлення до {bad} ядро не запускалось. Версію {bad} Mozok більше не пропонує, доки ви самі не попросите.")
    return True

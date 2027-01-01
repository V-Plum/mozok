"""Слід повернення до попередньої версії на Linux (AH-318).

Оновлює й повертає версію служба root (`packaging/linux/setup`); підсумок вона лишає в /var/lib/mozok-update/last.json,
куди ядро писати не може. Ядро раз розповідає про повернення в журналі й пам'ятає це у власному файлі.
"""
from __future__ import annotations
import json
import pathlib
import re

from . import paths

LAST = pathlib.Path("/var/lib/mozok-update/last.json")
TOLD = paths.STATE / "linux_update_told.json"
_VERSION = re.compile(r"\d{1,6}\.\d{1,6}\.\d{1,6}")


def note(journal, log, last: pathlib.Path = LAST, told: pathlib.Path = TOLD) -> bool:
    try:
        m = json.loads(last.read_text(encoding="utf-8"))
        at, how, back, bad = float(m["at"]), m["result"], m["from"], m["to"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if how not in ("rolled", "interrupted") or not (_VERSION.fullmatch(str(back)) and _VERSION.fullmatch(str(bad))):
        return False
    try:
        if json.loads(told.read_text(encoding="utf-8")) == at:
            return False
    except (OSError, ValueError):
        pass
    try:                                # спершу позначка: рядок у журналі не має повторюватись щозапуску
        told.write_text(json.dumps(at), encoding="utf-8")
    except OSError as e:
        log.warning("повернення версії: позначку не записано (%r) — у журнал не пишу, щоб не повторюватись", e)
        return False
    journal.add("оболонка", "update.rollback", True,
                f"Повернуто версію {back}: версія {bad} не запрацювала." if how == "rolled" else f"Повернуто версію {back}: оновлення до {bad} перервалось.")
    return True

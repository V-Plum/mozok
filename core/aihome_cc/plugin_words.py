"""Англійська для повідомлень описових перевірок (AH-189): у `en` плагіна стоїть шаблон, а перекладати треба готовий текст."""
from __future__ import annotations

import re

from . import i18n, plugin_settings

_SLOT = re.compile(r"\{(name|state|unit|entity)\}")


def message(template: str, en: dict, vals: dict) -> None:
    """Навчити i18n впізнавати текст, складений за шаблоном `message`, і складати його англійською."""
    if template not in en:
        return
    try:
        ours, theirs = (plugin_settings.fill("x" + t, vals)[1:] for t in (template, en[template]))      # «x»: лишитись рядком
    except plugin_settings.SettingsError:
        return
    rx, order, at = "", [], 0
    for m in _SLOT.finditer(ours):
        rx += re.escape(ours[at:m.start()]) + ("(.*?)" if m[1] == "unit" else "(.*)")
        order.append(m[1])
        at = m.end()
    pattern = re.compile("^" + rx + re.escape(ours[at:]) + "$", re.S)

    def make(*got) -> str:
        words = dict(zip(order, got))
        return _SLOT.sub(lambda m: words.get(m[1], ""), theirs)
    i18n._PATTERNS[:] = [p for p in i18n._PATTERNS if p[0].pattern != pattern.pattern] + [(pattern, make, ())]

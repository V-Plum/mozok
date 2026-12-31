"""Слова описових перевірок двома мовами (AH-189): текст складається за `message`, переклад — за його парою в `en`.

Перекладач отримує готову пару «цей текст → цей переклад» і впізнає лише точний збіг. Шаблонів сюди не давати: вони чіпляли б
чужі тексти, зокрема те, що людина схвалює в запиті агента."""
from __future__ import annotations

from . import i18n

KEEP = 2000                                # пар у пам'яті: найдавніші відпадають


def remember(text: str, english: str | None) -> None:
    if english and english != text:
        i18n.SAID.pop(text, None)
        i18n.SAID[text] = english
        while len(i18n.SAID) > KEEP:
            i18n.SAID.pop(next(iter(i18n.SAID)), None)


def say(c: dict, slots: dict, default: str) -> tuple[str, str | None]:
    """Готовий текст і його переклад. c["message_en"] ставить завантажувач плагіна."""
    def put(t: str) -> str:
        for k, x in slots.items():
            t = t.replace("{" + k + "}", str(x))
        return t
    text = put(str(c.get("message") or default))
    english = put(str(c["message_en"])) if c.get("message") and c.get("message_en") else None
    remember(text, english)
    return text, english

"""Чи можна текст другої думки показати поза вікном Mozok, тобто в Telegram (AH-328).

Вирішується один раз, коли думка готова, і саме за тим, що другий агент прочитав: параметри дії, слова розмови, його відповідь.
Пізніше цього вже не відтворити — розмова пішла далі, ядро перезапустилось. Він міг переказати пароль голим значенням, якого
окремо не впізнати, тож досить, щоб на секрет було схоже будь-що з прочитаного. Не вдалося перевірити — показувати не можна.
"""
from __future__ import annotations
import json
import re

from . import chat_text
from .chat_opinion import PREFIX
from .tg_secrets import holds_secret, knows

_TOKEN = re.compile(r"[^\s\"'`«»“”,;()\[\]{}<>]{8,}")


def _codes(text: str) -> set[str]:
    """Слова з літер і цифр разом: так виглядає пароль, названий без слова «пароль»."""
    return {t for t in (x.strip(".:!?…") for x in _TOKEN.findall(text)) if len(t) >= 8 and re.search(r"\d", t) and re.search(r"[^\W\d_]", t)}


def may_leave(facade, rec: dict, said: dict, opinion: dict) -> bool:
    """rec — запит, said — слова розмови, які дали другому агентові, opinion — його відповідь."""
    try:
        known = chat_text.known_secrets(facade)
        heard, texts = [str(x) for v in said.values() if v for x in ([w for row in v for w in row.values()] if isinstance(v, list) else [v])], [opinion["uk"], opinion["en"]]
        if holds_secret(rec.get("args"), known) or any(knows(x, known) or holds_secret({"text": x}, known, x) for x in (*heard, *texts)):
            return False
        args = json.dumps(rec.get("args"), ensure_ascii=False, default=str)
        read = " ".join((*heard, args.replace("\\n", " ")))
        # Запит розмови показано з даними, запит дії Mozok — назвою, ціллю, поясненням, наслідками й параметрами дії.
        shown = " ".join(str(x) for x in (rec.get("title"), rec.get("target"), rec.get("summary"), *(e.get("note") for e in rec.get("effects") or []), args if rec["id"].startswith(PREFIX) else "", *(p["value"] for p in rec.get("shown_params") or [])))
        # В обидва боки: пароль міг стояти впритул до іншого слова («admin:…»), у прочитаному чи в самій думці.
        return not any(code not in shown for text in texts for code in (*(c for c in _codes(read) if c in text), *(c for c in _codes(text) if c in read)))
    except Exception:                 # noqa: BLE001
        return False

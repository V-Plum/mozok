"""З якої розмови прийшов запит на дозвіл (AH-308): це записано в самому запиті, тож переживає перезапуск ядра."""
from __future__ import annotations


def origin_of(approvals, rid: str) -> dict:
    """Позначка для журналу (actions.ORIGIN), під якою виконується вирішений запит."""
    try:
        chat = approvals.get(rid).get("chat")
    except KeyError:
        chat = None                      # такого запиту немає: про це скаже саме рішення
    return {"approval": rid, "chat": chat or None}


def named(facade, rows: list[dict]) -> list[dict]:
    """Запити для вікна з назвою розмови: два однакові запити від двох розмов інакше не відрізнити."""
    reg = getattr(facade, "chats", None)
    find = (getattr(reg, "chats", None) or {}).get        # розмову можуть закрити просто зараз: питаємо раз
    return [dict(r, chat_title=c.meta.get("title") or "") if (c := find(r.get("chat"))) is not None else r for r in rows]

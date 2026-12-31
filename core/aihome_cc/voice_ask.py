"""Запитання до агента від пристрою з рівнем «запитання» (AH-325): голосовий агент Home Assistant без командного рядка.

Ключ такого пристрою лежить у налаштуваннях і копіях Home Assistant, тож виходимо з того, що він може бути в чужих
руках. Звідси два правила. Запитання ніколи не йде помічникові в термінал і не йде в розмову «Голос»: там діють дозволи,
які власник дав для себе. І розмова для них своя, з роллю voice (agent_roles.py): ні команд, ні файлів, а кожна дія —
запит, на який відповідають у вікні Mozok; сталі й тимчасові дозволи на неї не діють.
"""
from __future__ import annotations

from . import agent_roles

ROLE = "voice"
TITLE = "Голос, лише запитання"
KEY = "voice.ask_chat"


def conversation(facade):
    """Розмова для таких запитань. Записаній у налаштуваннях віримо, лише якщо роль у неї справді ця: інакше заводимо нову."""
    chat = facade.chats.chats.get(facade.config.get(KEY) or "")
    if chat is None or agent_roles.role_of(chat.meta) != ROLE:
        chat = facade.chats.create(TITLE, role=ROLE)
        facade.config.set(KEY, chat.meta["id"])
    return chat

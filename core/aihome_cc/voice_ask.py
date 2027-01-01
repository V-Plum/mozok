"""Запитання до агента від пристрою з рівнем «запитання» (AH-325): голосовий агент Home Assistant без командного рядка.

Ключ такого пристрою лежить у налаштуваннях і копіях Home Assistant, тож виходимо з того, що він може бути в чужих
руках. Запитання ніколи не йде помічникові в термінал і не йде в розмову «Голос»: там діють дозволи, які власник дав для
себе. Натомість у кожного пристрою своя розмова з роллю voice (agent_roles.py):
  * ні команд, ні файлів, а кожна дія — запит, на який відповідають у вікні Mozok; сталі дозволи на неї не діють;
  * порожня робоча тека, без налаштувань, хуків, CLAUDE.md і пам'яті дому: слова інших розмов сюди не потрапляють;
  * інший пристрій її не продовжить: під'єднали заново — розмова нова, а сказане зі старим ключем лишилось у старій
    (сама вона не зникає: закриває її людина).
Межі, щоб чужий ключ не заважав власникові: запитань за годину, часу на хід і запитів на схвалення, що чекають.
"""
from __future__ import annotations
import pathlib

from . import agent_choice, agent_roles, paths
from .chat_base import ChatError

ROLE = "voice"
FOLDER = paths.STATE / "voice_ask"
PER_HOUR = 60
PENDING = 3                                   # запитів на схвалення від таких розмов водночас: решта місць — іншим агентам
BUDGET = {"minutes": 3, "steps": 40}
QUEUED = "Агент ще зайнятий попереднім запитанням. Повторіть пізніше."
ASKING = "Агент чекає на дозвіл у вікні Mozok."
TOO_MANY = "Забагато запитань за годину. Спробуйте пізніше."
CROWDED = "Уже кілька запитів від голосу чекають на рішення у вікні Mozok. Нового не створено: скажіть про це."


def conversation(facade, session: str, name: str, folder: pathlib.Path = FOLDER):
    """Розмова пристрою session; name — його назва у вікні. Знайденій віримо, лише якщо роль і тека в неї справді ці."""
    place = getattr(facade.chats, "place", None)
    if place is None:
        folder.mkdir(parents=True, exist_ok=True)
        cwd = str(folder)
    else:                                         # агенти мають власного користувача (AH-321): теки ядра їм не видно
        try:
            cwd = place.voice_folder()
        except OSError as e:                      # інакше пристрій почув би лише «не вдалося»
            raise ChatError(str(e)) from e
    for chat in list(facade.chats.chats.values()):
        if chat.meta.get("guest") == session and agent_roles.role_of(chat.meta) == ROLE and chat.meta.get("cwd") == cwd \
                and agent_choice.installed(facade.chats, chat.PROVIDER):      # агента прибрали з комп'ютера — відповість інший
            return chat
    chat = facade.chats.create(f"Голос: {name}", cwd=cwd, role=ROLE, budget=dict(BUDGET))
    chat.meta["guest"] = session
    facade.chats.save()
    return chat


MARK = "(мовця не перевірено)"


def actor(chat) -> str:
    """Ким розмова називається в запиті на схвалення: власник має бачити, що просить голос, а не його власний агент."""
    name = " ".join(str(chat.meta.get("title") or "").removeprefix("Голос: ").replace(":", " ").split())      # за «: » журнал агентів ділить рядок
    return f"Голос «{name}» {MARK}"


def crowded(gateway, tool: str) -> bool:
    """Чи створив би цей виклик запит понад межу: черга запитів одна на всіх агентів, і голос не має її зайняти."""
    from .agent_gateway import TOOLS
    if (TOOLS.get(tool) or {}).get("read"):
        return False
    return sum(str(r.get("actor", "")).endswith(MARK) for r in gateway.approvals.pending()) >= PENDING

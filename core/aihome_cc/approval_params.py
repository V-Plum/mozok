"""Параметри, з якими агент просить виконати дію (AH-335): людина має бачити їх до «Дозволити».

Назва, ціль і опис дії — сталі слова з реєстру; від агента в запиті лише параметри, і саме вони вирішують, що станеться
(«перезапустити» чи «перезапустити, навіть якщо зайнято»). Тому вони стоять окремим переліком на картці й у Telegram, а
сталий дозвіл дається на дію рівно з тими параметрами, які власник бачив. Схоже на пароль — поле названо, значення приховано.
"""
from __future__ import annotations
import json

from . import chat_text
from .tg_secrets import holds_secret, knows, leaves

MAX = 8000                 # знаків на всі параметри: картка показує їх повністю, тож довших не приймаємо
MAX_ROWS = 100
MAX_KEY = 300              # довші параметри сталого дозволу не дістають: у переліку дозволів їх не прочитати
HIDDEN = chat_text.HIDDEN


def too_long(params: dict) -> bool:
    try:
        return len(json.dumps(params, ensure_ascii=False, default=str)) > MAX or len(leaves(params)) > MAX_ROWS
    except Exception:                 # noqa: BLE001 — не розібрати, то й не показати
        return True


def rows(facade, tool: str, args: dict) -> list[dict]:
    """Перелік для картки: [{name, value, hidden?}]. Порожньо — дія без параметрів або інструмент описує свої сам."""
    params = args.get("params") if tool == "action_run" else None
    if not params:
        return []
    found = leaves(params)
    try:
        known = chat_text.known_secrets(facade)
        secret = [knows(f"{k} {v}", known) or holds_secret({k.rpartition(".")[2]: v}, known, f"{k}: {v}") for k, v in found]
        if not any(secret) and holds_secret(params, known):      # видно лише з усього разом: {"name": "password", "value": …}
            secret = [True] * len(found)
        names = [chat_text.mask(k, known) for k, _v in found]    # назвою теж може бути що завгодно
    except Exception:                 # noqa: BLE001 — не перевірили: вважаємо, що секрет є
        names, secret = [HIDDEN] * len(found), [True] * len(found)
    return [{"name": n, "value": HIDDEN, "hidden": True} if s else {"name": n, "value": v} for n, (_k, v), s in zip(names, found, secret)]


def rule(aid: str, params: dict, title: str, target: str) -> dict | None:
    """Сталий дозвіл на дію. З параметрами — лише на рівно такі самі; None — такого дозволу дати не можна."""
    if not params:
        return {"key": f"action_run:{aid}", "title": title, "target": target}
    text = json.dumps(params, ensure_ascii=False, sort_keys=True, default=str)
    if len(text) > MAX_KEY or holds_secret(params, (), text):
        return None
    return {"key": f"action_run:{aid}?{text}", "title": title, "target": f"{target} ({', '.join(f'{k} = {v}' for k, v in leaves(params))})"}

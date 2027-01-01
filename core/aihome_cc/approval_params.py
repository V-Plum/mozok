"""Параметри, з якими агент просить виконати дію (AH-335): людина має бачити їх до «Дозволити».

Назва, ціль і опис дії — сталі слова з реєстру; від агента в запиті лише параметри, і саме вони вирішують, що станеться
(«перезапустити» чи «перезапустити, навіть якщо зайнято»). Тому вони стоять окремим переліком на картці й у Telegram, а
сталий дозвіл дається на дію рівно з тими параметрами, які власник бачив. Схоже на пароль — поле названо, значення приховано,
доки людина сама його не відкриє.

Перелік однозначний: різні параметри ніколи не виглядають однаково. Текст «false» — у лапках, а значення false — без; назва з
крапкою чи пробілом — теж у лапках; невидимі знаки й перемикачі напряму письма — видно.
"""
from __future__ import annotations
import json
import re

from . import chat_text
from .gateway_error import GatewayError
from .tg_secrets import holds_secret, knows
from .tg_text import visible

MAX = 8000                 # знаків на всі параметри: картка показує їх повністю, тож довших не приймаємо
MAX_ROWS = 100
MAX_KEY = 300              # довші параметри сталого дозволу не дістають: у переліку дозволів їх не прочитати
HIDDEN = chat_text.HIDDEN
_NAME = re.compile(r"[\w\-]+")


def _quoted(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def _text(v) -> str:
    """Значення одним записом. Рядок — як є, крім тих, що скидались би на щось інше: «false», «5», порожній, із пробілами скраю."""
    if not isinstance(v, str):
        return json.dumps(v, ensure_ascii=False, default=str)
    if not v or v != v.strip() or v[0] == '"':
        return _quoted(v)
    try:
        json.loads(v)
    except ValueError:
        return v
    except RecursionError:
        pass
    return _quoted(v)


def _leaves(params: dict) -> list[tuple[str, str, str, object]]:
    """Усі поля: (поле верхнього рівня, своя назва, повна назва для людини, значення)."""
    out: list[tuple[str, str, str, object]] = []

    def walk(v, top, own, shown):
        if isinstance(v, dict) and v:
            for k, x in v.items():
                k = str(k)
                name = k if _NAME.fullmatch(k) else _quoted(k)
                walk(x, k if top is None else top, k, f"{shown}.{name}" if shown else name)
        elif isinstance(v, (list, tuple)) and v:
            for i, x in enumerate(v, 1):
                walk(x, top, own, f"{shown}[{i}]")
        else:
            out.append((top, own, shown, v))
    walk(params, None, "", "")
    return out


def check_size(params: dict) -> None:
    """Запит, якого людина не прочитає, не приймаємо; обрізати не можна: сховане так само виконалось би."""
    try:
        long = len(json.dumps(params, ensure_ascii=False, default=str)) > MAX or len(found := _leaves(params)) > MAX_ROWS or sum(len(n) for _t, _o, n, _v in found) > MAX
    except Exception:                 # noqa: BLE001 — не розібрати, то й не показати
        long = True
    if long:
        raise GatewayError("Параметри дії задовгі: власник не зміг би прочитати їх у запиті.")


def _secret(params: dict, found: list, known) -> list[bool]:
    """Які рядки приховати. Видно лише з кількох полів разом ({"name": "password", "value": …}) — ховаємо те поле верхнього рівня, де вони
    стоять, а не все: інакше приманка сховала б і решту."""
    out = [knows(f"{own} {v}", known) or holds_secret({own: v}, known, f"{own}: {v}") for _top, own, _n, v in found]
    for top in dict.fromkeys(t for t, *_ in found):
        mine = [i for i, row in enumerate(found) if row[0] == top]
        if not any(out[i] for i in mine) and holds_secret({top: params.get(top)}, known):
            for i in mine:
                out[i] = True
    return out if any(out) or not holds_secret(params, known) else [True] * len(found)


def rows(facade, tool: str, args: dict) -> list[dict]:
    """Перелік для картки: [{name, value, hidden?}]. Порожньо — дія без параметрів або інструмент описує свої сам."""
    params = args.get("params") if tool == "action_run" else None
    if not params:
        return []
    found = _leaves(params)
    try:
        known = chat_text.known_secrets(facade)
        secret = _secret(params, found, known)
        names = [visible(chat_text.mask(n, known)) for _t, _o, n, _v in found]      # назвою теж може бути що завгодно
    except Exception:                 # noqa: BLE001 — не перевірили: вважаємо, що секрет є
        names, secret = [HIDDEN] * len(found), [True] * len(found)
    return [{"name": n, "value": HIDDEN, "hidden": True} if s else {"name": n, "value": visible(_text(row[3]))} for n, row, s in zip(names, found, secret)]


def rule(aid: str, params: dict, title: str, target: str) -> dict | None:
    """Сталий дозвіл на дію. З параметрами — лише на рівно такі самі; None — такого дозволу дати не можна."""
    if not params:
        return {"key": f"action_run:{aid}", "title": title, "target": target}
    text = json.dumps(params, ensure_ascii=False, sort_keys=True, default=str)
    if len(text) > MAX_KEY or holds_secret(params, (), text):
        return None
    told = ", ".join(f"{n} = {_quoted(v) if isinstance(v, str) else _text(v)}" for _t, _o, n, v in _leaves(params))
    return {"key": f"action_run:{aid}?{text}", "title": title, "target": visible(f"{target} ({told})")}


def unseen(rec: dict) -> bool:
    """Запит із часів, коли параметрів на картці не було: людина дозволила б те, чого не бачила."""
    return rec.get("tool") == "action_run" and bool((rec.get("args") or {}).get("params")) and not rec.get("shown_params")


def slim_rules(rules, level: str) -> list[dict]:
    """Перелік сталих дозволів для пристрою без повного рівня: параметри писав агент, тож тут лише назва."""
    return [dict(r, key=f"{r['key'].split('?', 1)[0]}?{i}", target="") if r["key"].startswith("action_run:") and "?" in r["key"] else r
            for i, r in enumerate(rules or [])] if level != "full" else rules

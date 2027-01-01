"""Параметри, з якими агент просить виконати дію (AH-335): людина має бачити їх до «Дозволити».

Назва, ціль і опис дії — сталі слова з реєстру; від агента в запиті лише параметри, і саме вони вирішують, що станеться
(«перезапустити» чи «перезапустити, навіть якщо зайнято»). Тому вони стоять окремим переліком на картці й у Telegram, а
сталий дозвіл дається на дію рівно з тими параметрами, які власник бачив. Схоже на пароль — поле названо, значення приховано,
доки людина сама його не відкриє.

Перелік однозначний: різні параметри ніколи не виглядають однаково. Будь-який текст — у лапках, тож без лапок стоїть лише
справжнє значення (false, 5), хай на що текст схожий; назва з крапкою чи пробілом — теж у лапках; невидимі знаки, перемикачі
напряму письма й довга порожнеча — кодом.
"""
from __future__ import annotations
import copy
import json
import re
import unicodedata

from . import chat_text
from .gateway_error import GatewayError
from .tg_secrets import LABELS, holds_secret, knows
from .tg_text import visible

MAX = 8000                 # знаків на всі параметри: картка показує їх повністю, тож довших не приймаємо
MAX_ROWS = 100
MAX_KEY = 300              # довші параметри сталого дозволу не дістають: у переліку дозволів їх не прочитати
HIDDEN = chat_text.HIDDEN
_NAME = re.compile(r"[\w\-]+")
_GAP = re.compile(r"(\n{4,})|((?: *\n){4,})|( {9,})")


def _gap(m) -> str:
    return f"\\n{{×{len(m[1])}}}" if m[1] else m[2].replace("\n", "\\n") if m[2] else f"\\u{{20×{len(m[3])}}}"


def _seen(text: str) -> str:
    """Знаки, яких людина не побачить, — кодом; довгий пропуск — лічильником, щоб він не відсунув решту за край."""
    text = _GAP.sub(_gap, text)
    return "".join(f"\\u{{{ord(c):x}}}" if c not in "\n " and (visible(c) != c or unicodedata.category(c) == "Zs") else c for c in text)


def _quoted(text: str) -> str:
    """Рядок у лапках, як у JSON, але з новими рядками як є. Зворотна риска в тексті подвоєна, тож коду, який ставить Mozok, не підробити."""
    return '"' + _seen("\n".join(json.dumps(x, ensure_ascii=False)[1:-1] for x in text.split("\n"))) + '"'


def _text(v) -> str:
    return _quoted(v) if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)


def _leaves(params: dict) -> list[tuple[tuple, str, str, object]]:
    """Усі поля: (шлях, своя назва, повна назва для людини, значення)."""
    out: list[tuple[tuple, str, str, object]] = []

    def walk(v, path, own, shown):
        if isinstance(v, dict) and v:
            for k, x in v.items():
                name = str(k) if _NAME.fullmatch(str(k)) and _seen(str(k)) == str(k) else _quoted(str(k))
                walk(x, (*path, k), str(k), f"{shown}.{name}" if shown else name)
        elif isinstance(v, (list, tuple)) and v:
            for i, x in enumerate(v):
                walk(x, (*path, i), own, f"{shown}[{i + 1}]")
        else:
            out.append((path, own, shown, v))
    walk(params, (), "", "")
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
    стоять, а не все: інакше приманка сховала б і решту. Щоразу дивимось на те, що лишилось би видним."""
    left = copy.deepcopy(params)
    out = [False] * len(found)

    def hide(i: int) -> None:
        out[i], at = True, left
        for step in found[i][0][:-1]:
            at = at[step]
        at[found[i][0][-1]] = None
    for i, (_path, own, _n, v) in enumerate(found):
        if knows(f"{own} {v}", known) or holds_secret({own: v}, known, f"{own}: {v}"):
            hide(i)
    near = {row[0][:-1] for i, row in enumerate(found) if out[i] and (row[1] in LABELS or isinstance(row[0][-1], int))}
    for i, row in enumerate(found):       # сховано назву чи елемент переліку: без них сусіднє значення секретом уже не виглядає
        if row[0][:-1] in near:
            hide(i)
    for top in params:
        if holds_secret({top: left[top]}, known):
            for i, row in enumerate(found):
                if row[0][0] == top:
                    hide(i)
    return [True] * len(found) if holds_secret(left, known) else out


def rows(facade, tool: str, args: dict) -> list[dict]:
    """Перелік для картки: [{name, value, hidden?}]. Порожньо — дія без параметрів або інструмент описує свої сам."""
    params = args.get("params") if tool == "action_run" else None
    if not params:
        return []
    found = _leaves(params)
    try:
        known = chat_text.known_secrets(facade)
        secret = _secret(params, found, known)
        names = [chat_text.mask(n, known) for _t, _o, n, _v in found]      # назвою теж може бути що завгодно
    except Exception:                 # noqa: BLE001 — не перевірили: вважаємо, що секрет є
        names, secret = [HIDDEN] * len(found), [True] * len(found)
    return [{"name": n, "value": HIDDEN, "hidden": True} if s else {"name": n, "value": _text(row[3])} for n, row, s in zip(names, found, secret)]


def rule(aid: str, params: dict, title: str, target: str) -> dict | None:
    """Сталий дозвіл на дію. З параметрами — лише на рівно такі самі; None — такого дозволу дати не можна."""
    if not params:
        return {"key": f"action_run:{aid}", "title": title, "target": target}
    text = json.dumps(params, ensure_ascii=False, sort_keys=True, default=str)
    if len(text) > MAX_KEY or holds_secret(params, (), text):
        return None
    told = ", ".join(f"{n} = {_text(v)}" for _p, _o, n, v in _leaves(params)).replace("\n", "\\n")
    return {"key": f"action_run:{aid}?{text}", "title": title, "target": f"{target} ({told})"}


def unseen(rec: dict) -> bool:
    """Запит із часів, коли параметрів на картці не було: людина дозволила б те, чого не бачила."""
    return rec.get("tool") == "action_run" and bool((rec.get("args") or {}).get("params")) and not rec.get("shown_params")


def slim_rules(rules, level: str) -> list[dict]:
    """Перелік сталих дозволів для пристрою без повного рівня: параметри писав агент, тож тут лише назва."""
    return [dict(r, key=f"{r['key'].split('?', 1)[0]}?{i}", target="") if r["key"].startswith("action_run:") and "?" in r["key"] else r
            for i, r in enumerate(rules or [])] if level != "full" else rules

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
from .tg_secrets import LABELS, TooBig, holds_secret, knows
from .tg_text import visible

MAX = 8000                 # знаків на всі параметри: картка показує їх повністю, тож довших не приймаємо
MAX_ROWS = 100
MAX_KEY = 300              # довші параметри сталого дозволу не дістають: у переліку дозволів їх не прочитати
HIDDEN = chat_text.HIDDEN
_ENTITY = re.compile(r"[a-z_]+\.[a-z0-9_]+")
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


def masked(facade, params: dict) -> dict:
    """Параметри для журналу (AH-340): назви й значення як є, схоже на секрет — приховано. Не перевірили — приховано все."""
    if not params:
        return {}
    try:
        found, known = _leaves(params), chat_text.known_secrets(facade)
        out = copy.deepcopy(params)
        if any(chat_text.mask(n, known) != n for _p, _o, n, _v in found):
            return {HIDDEN: HIDDEN}
        for (path, *_), hide in zip(found, _secret(params, found, known)):
            if hide:
                at = out
                for step in path[:-1]:
                    at = at[step]
                at[path[-1]] = HIDDEN
        return out
    except Exception:                 # noqa: BLE001
        return {HIDDEN: HIDDEN}


def scrubbed(facade, params: dict, text: str) -> str:
    """Підсумок чи помилка дії без значень, які в її параметрах приховано: дія часто цитує те, що їй дали."""
    try:
        return _unquoted(params, text, chat_text.known_secrets(facade))
    except Exception:                 # noqa: BLE001
        return HIDDEN


def _unquoted(params: dict, text: str, known) -> str:
    found = _leaves(params)
    try:
        secret = [v for (_p, _o, _n, v), hide in zip(found, _secret(params, found, known)) if hide]
    except TooBig:                    # завеликі, щоб звірити разом: вважаємо секретом кожне довше значення, крім назв сутностей і служб
        secret = [v for _p, own, _n, v in found if len(str(v)) >= 6 and (not _ENTITY.fullmatch(str(v)) or holds_secret({own: v}, known, f"{own}: {v}"[:MAX]))]
    forms = {f for v in secret if v is not None and not isinstance(v, bool) for f in _forms(v)} - {""}
    if forms:                         # одним проходом і від найдовшого: коротке значення не відкриє хвоста довшого
        text = re.sub("|".join(re.escape(f) if len(f) > 3 else rf"(?<!\w){re.escape(f)}(?!\w)" for f in sorted(forms, key=len, reverse=True)), HIDDEN, text)
    return chat_text.mask(text, known)


def _forms(v) -> tuple:
    """Якими текст цитує значення: як є, з repr і з JSON (лапки, зворотні риски й нові рядки там екрановано)."""
    s = str(v)
    return s, repr(s)[1:-1], json.dumps(s)[1:-1], json.dumps(s, ensure_ascii=False)[1:-1]


def _told(tool: str, args: dict) -> dict:
    """Що з прохання агента не сказано назвою, ціллю й описом: параметри дії й висновок про оновлення (його слова)."""
    if tool == "update_review":
        return {k: v for k, v in args.items() if k != "entity" and v}
    return (args.get("params") or {}) if tool == "action_run" else {}


def rows(facade, tool: str, args: dict) -> list[dict]:
    """Перелік для картки: [{name, value, hidden?}]. Порожньо — дія без параметрів або інструмент описує свої сам."""
    params = _told(tool, args)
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


def _with(params: dict) -> str:
    return " (" + ", ".join(f"{n} = {_text(v)}" for _p, _o, n, v in _leaves(params)).replace("\n", "\\n") + ")"


def rule(base: str, params: dict, title: str, target: str) -> dict | None:
    """Сталий дозвіл на дію чи виклик base. З параметрами — лише на рівно такі самі; None — такого дозволу дати не можна."""
    if not params:
        return {"key": base, "title": title, "target": target}
    text = json.dumps(params, ensure_ascii=False, sort_keys=True, default=str)
    if len(text) > MAX_KEY or holds_secret(params, (), text):
        return None
    return {"key": f"{base}?{text}", "title": title, "target": target + _with(params)}


def for_chat(facade, rec: dict) -> str:
    """Дія й ціль для звичайного сповіщення в Telegram: ціль інколи називає агент, тож схожого на пароль чат не отримує."""
    text = f"{rec['title']}: {rec['target']}"
    try:
        return rec["title"] if holds_secret({"text": text}, chat_text.known_secrets(facade), text) else text
    except Exception:                 # noqa: BLE001 — не перевірили: вважаємо, що секрет є
        return rec["title"]


def journal_rule(r: dict) -> tuple[str, dict | None]:
    """Сталий дозвіл для журналу: (рядок, параметри запису). Слова агента — у параметрах: рядок бачать і ті, кому їх не показуємо."""
    if "?" not in r["key"]:
        return f"{r['title']} — {r['target']}", None
    try:
        tail = _with(json.loads(r["key"].split("?", 1)[1]))
        target = r["target"][:-len(tail)] if r["target"].endswith(tail) else ""
    except (ValueError, AttributeError, TypeError):
        target = ""
    return r["title"] + (f" — {target}" if target else ""), {"rule": r["target"]}


# Поля, які в журнал пише саме ядро, — лише в його власних рядках: параметр дії теж може зватися title.
_OBJECT = ("kind", "id", "entity")
_OWN = {"ha.config.save": _OBJECT, "ha.config.delete": _OBJECT, "ha.changes.restore": _OBJECT, "agents.send": ("chars",), "voice.turn": ("chars",), "mcp.call": ("title", "target")}


def slim_row(row: dict, agent: bool = False) -> dict:
    """Рядок журналу для агентів і пристроїв без повного рівня: без параметрів, які хтось дав дії (їх міг написати агент), також у рядках,
    записаних до AH-340. Агентові — й без тексту чужої помилки: він цитує те, що просили."""
    p, name = row.get("params"), str(row.get("action") or "")
    if name == "mcp.rule" and not (isinstance(p, dict) and "rule" in p) and " = " in str(row.get("result")):
        row = dict(row, result=str(row["result"]).split(" (", 1)[0])
    if not isinstance(p, dict):
        return row
    own = ("title", "target", *(() if agent else ("error",))) if name.startswith("failed.") else _OWN.get(name, ())
    row = dict(row, params={k: v for k, v in p.items() if k in ("chat", "approval", *own)})
    if name.startswith("failed.") and not agent:      # помилка старого рядка могла цитувати пароль
        row["result"] = chat_text.mask(str(row.get("result") or ""))
        row["params"] = {k: chat_text.mask(v) if k == "error" and isinstance(v, str) else v for k, v in row["params"].items()}
    if old := {k: v for k, v in p.items() if k not in row["params"] and k not in ("args", "rule", "error")}:      # рядок до AH-340: підсумок міг їх цитувати
        try:
            row["result"] = _unquoted(old, str(row.get("result") or ""), ())
        except Exception:             # noqa: BLE001
            row["result"] = HIDDEN
    return dict(row, result=f"{p.get('title', '')} — {p.get('target', '')}") if agent and name.startswith("failed.") else row


def forget(rec: dict) -> bool:
    """Вирішений запит за 15 хвилин: виконувати вже нічого, тож слова й параметри агента з диска прибираємо. Лишаються дія, ціль, підсумок і
    пояснення — без того, що схоже на пароль: з них складається перелік «що робили агенти»."""
    gone = [k for k in ("args", "shown_params", "effects", "opinion") if k in rec] + (["rule"] if rec.get("rule") else [])
    for k in gone:
        rec.pop(k)
    if gone and isinstance(rec.get("summary"), str):
        rec["summary"] = chat_text.mask(rec["summary"])
    return bool(gone)


def unseen(rec: dict) -> bool:
    """Запит із часів, коли параметрів на картці не було: людина дозволила б те, чого не бачила."""
    if rec.get("tool") == "update_install" and "to" not in (rec.get("args") or {}):      # версії в запиті немає: невідомо, яку дозволять (AH-340)
        return True
    return rec.get("tool") == "action_run" and bool((rec.get("args") or {}).get("params")) and not rec.get("shown_params")


def slim_rules(rules, level: str) -> list[dict]:
    """Перелік сталих дозволів для пристрою без повного рівня: параметри писав агент, тож тут лише назва."""
    return [dict(r, key=f"{r['key'].split('?', 1)[0]}?{i}", target="") if r["key"].startswith(("action_run:", "ha_call:")) and "?" in r["key"] else r
            for i, r in enumerate(rules or [])] if level != "full" else rules

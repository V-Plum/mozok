"""Власні ролі агентів (AH-302): що описала людина у вікні, мовою запобіжників.

Роль складається з двох переліків: розділи Mozok («лише читати» чи «читати й просити зміни») і можливості самого CLI (файли,
правки, команди, вебпошук). Чого в переліку немає, того немає: новий інструмент до власної ролі сам не потрапить.

Ядро знає роль за її id. Хук ядра не питає і файлів не читає: визначення їде до нього самою назвою (`wire`), тож запущена
розмова має рівно ту роль, з якою стартувала, хай що станеться з файлом ролей. Сховище — role_store.py.
Модуль без залежностей: його читають хуки обох CLI, що стартують на кожен виклик.
"""
from __future__ import annotations
import base64
import json
import re

ID = re.compile(r"own-[0-9a-f]{8}")
_WIRE = "own_"
MAX_TITLE, MAX_NOTE, MAX_TEXT = 40, 200, 4000

# Розділи Mozok: (назва, пояснення, інструменти — повні назви або початок із «_» у кінці). Інструмент без розділу власна роль не має.
AREAS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "home": ("Дім", "Пристрої, історія, автоматизації, модель дому; кадри камер і дашбордів — за вашою згодою", ("ha_", "data_", "camera_look", "dashboard_look", "checks_list")),
    "updates": ("Оновлення й перезапуски", "Оновлення та перезапуски Home Assistant", ("updates_list", "update_install", "update_review", "restart", "restart_targets", "ops_status")),
    "network": ("Мережа", "Роутер, точки доступу, пристрої в мережі", ("net_",)),
    "mozok": ("Mozok", "Огляд і журнал усього Mozok, зокрема дому й мережі; завдання, дії, перевірки, сповіщення, налаштування. Зі змінами — ще й повідомлення іншим агентам, які цієї ролі не мають", ("state", "journal", "actions_list", "action_run", "check_set", "job_", "jobs_list", "agents_list", "agent_send",
                                                                                 "notifications_mute", "window_look", "setup_", "adapt_")),
    "board": ("Дошка", "Задачі для агентів", ("board_",)),
}
ALWAYS = ("guide", "dry_run", "approval_status")      # довідник і стан власних запитів: самі нічого не роблять
LOOKS = ("camera_look", "dashboard_look", "window_look")      # нічого не міняють, але про кожен кадр шлюз питає людину: є й у рівні «читати»
LEVELS = ("read", "act")

CLI: dict[str, tuple[str, str]] = {
    "files": ("Читати файли", "Будь-які файли на цьому комп'ютері, крім ключів Mozok"),
    "edit": ("Правити файли", "Разом із читанням"),
    "shell": ("Виконувати команди", "Командою можна прочитати чи змінити що завгодно, зокрема файли"),
    "web": ("Шукати в інтернеті", "Пошук і читання сторінок"),
}

_rows: dict[str, dict] = {}              # id → роль; ставить role_store, лише звірені


def publish(rows: list[dict]) -> None:
    global _rows
    _rows = {r["id"]: r for r in rows}


def listed() -> list[dict]:
    return list(_rows.values())


def known(role: str) -> bool:
    return role in _rows


def version(role: str) -> str:
    """Роль разом з усім її вмістом: чи та це роль, з якою щойно готували запуск."""
    return json.dumps([role, _rows.get(role)], sort_keys=True)


def brief(r: dict) -> str:
    """Можливості ролі одним рядком, назвами з коду: для журналу."""
    return " ".join([*(f"{a}:{v}" for a, v in r["areas"].items()), *r["cli"], *(["ask"] if r["ask"] else [])])


LOST = "Власної ролі немає: її вилучено або переліку ролей ще не звірено. Подивіться «Агенти → Ролі»."


def lost(row: dict) -> bool:
    """Чи це id власної ролі, якої зараз немає (на відміну від зіпсованого поля чи ролі іншої версії)."""
    role = row.get("role")
    return isinstance(role, str) and bool(ID.fullmatch(role)) and role not in _rows


def find(role: str) -> dict | None:
    """Роль за id (у ядрі) або за назвою, що несе визначення (у хуку)."""
    return _rows.get(role) or _unwire(role)


def role_words() -> dict:
    """Назви розділів і можливостей: ними вікно каже людині, що роль дозволяє."""
    return {"areas": [{"id": k, "title": t, "note": n} for k, (t, n, _names) in AREAS.items()],
            "cli": [{"id": k, "title": t, "note": n} for k, (t, n) in CLI.items()]}


def wire(role: str) -> str:
    """Назва ролі для запуску CLI: вбудована — як є, власна — разом із визначенням, без тексту для агента."""
    r = _rows.get(role)
    if r is None:
        return role
    body = json.dumps({k: r[k] for k in ("title", "areas", "cli", "ask")}, sort_keys=True).encode("ascii")
    return _WIRE + base64.urlsafe_b64encode(body).decode("ascii").rstrip("=")


def _unwire(role: str) -> dict | None:
    if not isinstance(role, str) or not role.startswith(_WIRE):
        return None
    try:
        text = role[len(_WIRE):]
        r = json.loads(base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True))
        return r if shape(r) else None
    except (ValueError, TypeError, KeyError):
        return None


def shape(r) -> bool:
    """Чи це справді роль: із пошкодженої не виходить «дозволено все»."""
    return (isinstance(r, dict) and isinstance(r.get("title"), str) and bool(r["title"]) and isinstance(r.get("ask"), bool)
            and isinstance(r.get("areas"), dict) and all(k in AREAS and v in LEVELS for k, v in r["areas"].items())
            and isinstance(r.get("cli"), list) and all(isinstance(c, str) and c in CLI for c in r["cli"]))


def has_tool(r: dict, tool: str, read: bool) -> bool:
    """Чи має роль інструмент Mozok (назва без mozok_)."""
    if tool in ALWAYS:
        return True
    area = area_of(tool)
    return area in r["areas"] and (read or tool in LOOKS or r["areas"][area] == "act")


def area_of(tool: str) -> str:
    return next((a for a, (_t, _n, names) in AREAS.items() if any(tool == n or n.endswith("_") and tool.startswith(n) for n in names)), "")


def words(r: dict) -> str:
    """Що сказати агентові: спершу межі, складені з визначення, потім слова людини."""
    def part(level):
        return ", ".join(a for a in AREAS if r["areas"].get(a) == level) or "none"
    cli = {"files": "read files", "edit": "edit files", "shell": "run shell commands", "web": "search the web"}
    return ("You work in a role that the owner defined. Anything outside it is not available, and the owner is not asked about it: say what is missing and leave it to the owner.\n"
            f"Mozok tools (mozok_*) you may use for reading and for requesting changes: {part('act')}; only for reading: {part('read')}.\n"
            f"Besides Mozok you can: {', '.join(cli[c] for c in CLI if c in r['cli']) or 'nothing else'}."
            + (" Every change is approved by the owner one by one; standing permissions do not apply." if r["ask"] else "")
            + (f"\n\nThe owner's instructions for this role:\n{r['text']}" if r.get("text") else ""))

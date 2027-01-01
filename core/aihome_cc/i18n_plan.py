"""Англійська для пояснення в запиті на схвалення (AH-189): застереження «⚠ …», рядок «ⓘ …» про тригери й пояснення
мережевих дій. Далі в тому самому тексті йде вміст, який схвалює людина (YAML, зміна, дані служби): він лишається дослівно,
тому перекладаються лише рядки, які пише Mozok, — на початку або в тексті, що весь складається з них.

Слова беруться з ha_check.py, ha_limits.py, ha_tools.py і network_mcp.py; повноту стереже tests/test_i18n_plan.py."""
from __future__ import annotations

import re

# Назви й сталі пояснення запитів; i18n.py додає їх до свого словника.
TEXTS = {
    "Запустити завдання": "Run a job",
    "Завдання запуститься зараз, поза розкладом.": "The job will start now, outside its schedule.",
    "Поставити завдання на паузу": "Pause a job",
    "Зняти завдання з паузи": "Resume a job",
    "Завдання не запускатиметься за розкладом, доки його не ввімкнуть.": "The job will not run on its schedule until it is switched on again.",
    "Завдання знову запускатиметься за розкладом.": "The job will run on its schedule again.",
    "Вимкнути сповіщення": "Mute notifications",
    "Пуші про проблеми в домі не надходитимуть увесь цей час.": "Notifications about problems at home will not arrive during this time.",
    "Зняти Mute сповіщень": "Unmute notifications",
    "Сповіщення знову надходитимуть.": "Notifications will arrive again.",
    "Увімкнути перевірку": "Switch a check on",
    "Поставити перевірку на паузу": "Pause a check",
    "Вартовий знову стежитиме за цим.": "The watchdog will watch this again.",
    "Вартовий перестане стежити за цим і не повідомить про проблему.": "The watchdog will stop watching this and will not report a problem.",
    "Написати в сесію агента": "Write to an agent's session",
    "Перевірити модель будинку": "Check the house model",
    "Генератор у пробному режимі; файли моделі не змінюються.": "The generator runs in trial mode; the model files do not change.",
    "Перегенерувати модель будинку": "Regenerate the house model",
    "Файли зон буде переписано з реєстрів Home Assistant: пристрої й сутності — заново, вписане вручну (ризики, типи зон, нотатки) генератор зберігає. Home Assistant лише читається.":
        "The zone files will be rewritten from the Home Assistant registries: devices and entities anew, while what was entered by hand (risks, zone types, notes) is kept. "
        "Home Assistant is only read.",
    "Зняти колектор з паузи": "Resume the collector",
    "Колектор знову записуватиме події.": "The collector will record events again.",
    "Поставити колектор на паузу": "Pause the collector",
    "Колектор перестане записувати події дому. Після зняття паузи пропущене дозаповниться з історії Home Assistant, якщо пауза тривала до 12 годин; довша пауза лишиться в даних розривом.":
        "The collector will stop recording the home's events. Once resumed, it fills in what was missed from the Home Assistant history if the pause lasted up to 12 hours; "
        "a longer pause stays a gap in the data.",
}
_KINDS = {"автоматизація": "automation", "скрипт": "script", "сцена": "scene"}
_CONFIG = re.compile(r"^(Змінити|Створити|Видалити): (автоматизація|скрипт|сцена)$")
_VERBS = {"Змінити": "Change", "Створити": "Create", "Видалити": "Delete"}
_TYPED = re.compile(r"^У термінал сесії буде набрано й надіслано текст: «(.*)»$", re.S)

_ID = r"[a-z_0-9]+\.[a-z0-9_]+"
_BEFORE = " It was in the text before."

# Причини, з яких вміст не видно: частина застережень про сутність.
_WHY = {
    "описано в YAML": "it is written in YAML",
    "дії задає шаблон (blueprint)": "its actions come from a blueprint",
    "склад цієї сцени Home Assistant не показує": "Home Assistant does not show what this scene contains",
}
_why = "|".join(re.escape(x) for x in _WHY)

_NOTES = [(re.compile("^" + rx + "$", re.S), en) for rx, en in (
    (r"Дії задає шаблон \(blueprint\): тут їх не видно\.", "The actions come from a blueprint: they cannot be seen here."),
    (r"Цих сутностей уже немає, але вони були в тексті раніше: (.+)", "These entities no longer exist, but they were in the text before: {0}"),
    (r"Що саме робить кнопка, з назви не видно\.", "The name does not tell what the button does."),
    (rf"({_ID}): що саме робить кнопка, з назви не видно\.", "{0}: the name does not tell what the button does."),
    (rf"({_ID}): була в тексті раніше\.", "{0}: it was in the text before."),
    (rf"({_ID}): служба інтеграції, її ціль тут не перевіряється; у тексті це було раніше\.",
     "{0}: a service of an integration, its target is not checked here; it was in the text before."),
    (rf"({_ID}): склад обчислює шаблон; у тексті це було раніше\.", "{0}: a template works out what it contains; it was in the text before."),
    (rf"({_ID}): склад обчислює шаблон, тож не видно, чого він торкнеться\. Назвіть сутності поіменно\.",
     "{0}: a template works out what it contains, so what it will touch cannot be seen."),
    (rf"({_ID}): ціль обчислює шаблон, а серед сутностей «([a-z_0-9]+)» є закриті від агентів, тож не видно, чого вона торкнеться\. Назвіть сутності поіменно\.",
     "{0}: a template works out the target, and some “{1}” entities are closed to agents, so what it will touch cannot be seen."),
    (rf"({_ID}) діє на всю зону, мітку чи пристрій\.", "{0} acts on a whole area, label or device."),
    (rf"({_ID}): ціль обчислює шаблон\.", "{0}: a template works out the target."),
    (r"Подія «(.*)»: її можуть слухати інші автоматизації\.", "Event “{0}”: other automations may listen to it."),
    (r"Дія пристрою посилається на невідому сутність; у тексті це було раніше\.", "A device action refers to an unknown entity; it was in the text before."),
    (r"Дія пристрою через (mqtt|zha|zwave_js)\.", "A device action through {0}."),
    (r"Зараз клієнт на іншій точці\. Якщо цю він чує погано, то лишиться без мережі, доки закріплення не знімуть\.",
     "The client is on another access point now. If it hears this one badly, it stays without a network until the pin is removed."),
    (r"Новий канал може заважати мережі Zigbee\.", "The new channel may interfere with the Zigbee network."),
)]
_UNSEEN = re.compile(rf"^({_ID}): ({_why})(?:; у тексті це було раніше\.|, тож не видно, що вона робитиме, коли її ввімкнуть\.)$")
_INSIDE = re.compile(rf"^Усередині ({_ID}): (.+)$", re.S)
_AGO = " У тексті це було раніше."

_FIRES = re.compile(r"^За останні ([\d.]+) (доби|год) тригери спрацювали б разів: (\d+) \(умови не враховано\)(?:; востаннє ([\d.:, ]+?))?\."
                    r"(?: Не пораховано: (.+)\.)?$")

# Пояснення, які Mozok пише цілком: текст, що складається лише з таких рядків.
_LINES = [(re.compile("^" + rx + "$"), en) for rx, en in (
    (r"З'єднання обірветься на кілька секунд, далі клієнт під'єднається сам\.", "The connection drops for a few seconds, then the client reconnects by itself."),
    (r"Клієнт сам обиратиме точку\.", "The client will choose the access point itself."),
    (r"Точка: (.+)\. На інші клієнт більше не переходитиме\.", "Access point: {0}. The client will not move to others any more."),
    (r"Потужність: (\S+) → (\S+)", "Power: {0} → {1}"),
    (r"Канал: (\S+) → (\S+)", "Channel: {0} → {1}"),
    (r"Поріг відсікання: (\S+) → (\S+) dBm", "Minimum signal: {0} → {1} dBm"),
    (r"Клієнтів на цьому радіо: (\d+); під час зміни вони можуть відпасти на кілька секунд\.",
     "Clients on this radio: {0}; they may drop for a few seconds during the change."),
    (r"Вимкнеться і знову ввімкнеться «(.*?)»\.", "“{0}” will switch off and on again."),
    (r"Вимкнеться і знову ввімкнеться «(.*?)»\. Разом із ним — те, що під'єднано через нього кабелем: (.+)\.",
     "“{0}” will switch off and on again, along with what is wired through it: {1}."),
)]
_COPY = "Копія лишиться в Mozok, її можна буде повернути."


def note(text: str) -> str:
    """Одне застереження без знака «⚠». Невідоме лишається як є."""
    tail = ""
    if text.endswith(_AGO):
        text, tail = text[:-len(_AGO)], _BEFORE
    m = _INSIDE.match(text)
    if m:
        return f"Inside {m[1]}: {note(m[2])}{tail}"
    m = _UNSEEN.match(text)
    if m:
        end = "; it was in the text before." if text.endswith("раніше.") else ", so what it will do once enabled cannot be seen."
        return f"{m[1]}: {_WHY[m[2]]}{end}{tail}"
    return _fill(_NOTES, text, text) + tail


def _fill(table, text: str, other):
    for rx, en in table:
        m = rx.match(text)
        if m:
            return en.format(*m.groups())
    return other


def _fires(text: str) -> str:
    m = _FIRES.match(text)
    if not m:
        return text
    return (f"Over the last {m[1]} {'days' if m[2] == 'доби' else 'h'} the triggers would have fired {m[3]} times (conditions are not counted)"
            + (f"; most recently {m[4]}" if m[4] else "") + "." + (f" Not counted: {m[5]}." if m[5] else ""))


def _line(x: str) -> str | None:
    if x.startswith("⚠ "):
        return "⚠ " + note(x[2:])
    if x.startswith("ⓘ "):
        return "ⓘ " + _fires(x[2:])
    return None


def translate(text: str) -> str | None:
    """Англійський текст пояснення або None, якщо це не воно."""
    m = _CONFIG.match(text)
    if m:
        return f"{_VERBS[m[1]]}: {_KINDS[m[2]]}"
    m = _TYPED.match(text)
    if m:                                            # слова агента: дослівно
        return f"This text will be typed and sent in the session's terminal: “{m[1]}”"
    lines = text.split("\n")
    whole = [_line(x) or _fill(_LINES, x, None) for x in lines]
    if all(whole):                                   # усе написав Mozok
        return "\n".join(whole)
    if text == _COPY or text.startswith(_COPY + "\n\n"):
        return "A copy stays in Mozok and can be put back." + text[len(_COPY):]
    n = next((i for i, x in enumerate(lines) if _line(x) is None), len(lines))
    return "\n".join([_line(x) for x in lines[:n]] + lines[n:]) if n else None

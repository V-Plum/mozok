"""Що саме запам'ятовує «Завжди дозволяти» в розмові (AH-324).

Інструмент, що виконує команди, дозволяється не цілком, а разом із самою командою: «завжди» на Bash означало б будь-яку
команду без запиту, у дорученні ще й без людини поруч. Решта інструментів — як і були, за назвою. Дозвіл на час (AH-240)
лишається на весь інструмент: він короткий, і власник зазвичай поруч.
"""
from __future__ import annotations
import json
import re

COMMAND_TOOLS = ("Bash", "PowerShell", "Monitor", "CodexInput")
# Права, яких Codex просить окремо від команди. Мережа запам'ятовується разом з адресою, а ширші права й запис у теку — ніколи:
# з назви самого інструмента не видно, на що саме людина погодилась (AH-345).
NETWORK, RIGHTS = "CodexNetwork", ("CodexPermissions", "CodexFolderWrite")
NEVER = (*RIGHTS, "CodexInput")
MAX_RULE = 4000               # довшу команду щоразу питаємо: у переліку дозволів її однаково не прочитати
# Поля, від яких зміст команди не залежить. Решта (тека Codex, запуск без пісочниці CLI) — частина дозволу.
_ASIDE = {"command", "description", "reason", "timeout", "timeout_ms", "run_in_background", "persistent"}


def rule_of(tool: str, data) -> str | None:
    """Назва правила для цього виклику; None — сталого правила для нього не буває (команди не видно або вона задовга)."""
    if tool in NEVER:             # CodexInput: видно лише програму, а не те, що їй напишуть: «завжди» означало б будь-що
        return None
    if tool == NETWORK:
        host, protocol = (str((data if isinstance(data, dict) else {}).get(k) or "").strip().lower() for k in ("host", "protocol"))
        return f"{NETWORK}: {protocol or 'any'}://{host}" if re.fullmatch(r"[\w.:\[\]-]{1,255}", host, re.A) and re.fullmatch(r"[\w-]{0,20}", protocol, re.A) else None
    if tool not in COMMAND_TOOLS:
        return tool or None
    command = data.get("command") if isinstance(data, dict) else None
    if not isinstance(command, str) or not command.strip():
        return None
    extra = {str(k): v for k, v in data.items() if k not in _ASIDE and v not in (None, "", False)}
    # Додаткове — перед двокрапкою: сама команда не може прикинутись дозволом для іншої теки.
    rule = tool + (" " + json.dumps(extra, ensure_ascii=False, sort_keys=True, default=str) if extra else "") + ": " + command.strip(" \t\r\n")
    try:
        rule.encode("utf-8")
    except UnicodeEncodeError:    # такий рядок не записався б у файл разом з усіма іншими
        return None
    return rule if len(rule) <= MAX_RULE else None


def hour_of(tool: str, data) -> str | None:
    """Ключ дозволу на час: інструмент цілком, а для мережі — лише ця адреса."""
    return rule_of(tool, data) if tool == NETWORK else tool or None


def only_once(tool: str, data) -> bool:
    """Ширші права й запис у теку дозволяють лише на один раз, як і мережу, адреси якої не розібрати: ні «завжди», ні «на годину»."""
    return tool in RIGHTS or tool == NETWORK and rule_of(tool, data) is None


def narrow(rules) -> list[str]:
    """Збережені правила без загальних дозволів на командний рядок і на права Codex: їх давали до AH-324 й AH-345, і тепер вони не діють."""
    return [r for r in rules if isinstance(r, str) and r and r not in (*COMMAND_TOOLS, NETWORK, *NEVER)] if isinstance(rules, list) else []


def short(rule: str) -> str:
    """Правило для журналу: перший рядок, не довше за 160 символів."""
    line = rule.split("\n", 1)[0]
    return line[:160] + "…" if len(line) > 160 or line != rule else rule

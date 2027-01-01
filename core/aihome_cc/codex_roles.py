"""Ролі (agent_roles.py) мовою Codex (AH-301): що з його інструментів роль має і з якими налаштуваннями він запускається.

Інструменти в Codex інші, ніж у Claude Code: файли він читає командами оболонки, тож «лише читати файли» тут немає —
наглядач бачить дім через mozok_*, а файлів на комп'ютері не відкриває. Перелік нижче — те, що роль має; усе інше,
зокрема невідоме, — відмова. Модуль без залежностей: його читає й хук (codex_guard.py), що стартує на кожен виклик.
"""
from __future__ import annotations
import os

OWN = ("mcp__mozok__",)                  # інструменти Mozok: їх обмежує шлюз, за роллю розмови
SHELL, PATCH = "Bash", "apply_patch"     # так їх називає хукам сам Codex, на будь-якій системі
_CALM = frozenset({"update_plan", "request_user_input", "clockcurr_time"})      # власні списки, питання людині, годинник
TOOLS: dict[str, frozenset] = {"watcher": _CALM, "network": _CALM, "maker": _CALM | {SHELL, PATCH}}
# Що буває у стрічці подій Codex без жодної дії назовні. Дії (команда, правка, інструмент MCP) перевіряються окремо.
_TALK = frozenset({"userMessage", "agentMessage", "reasoning", "plan", "contextCompaction", "hookPrompt", "functionCallOutput"})
_ACTS = {"commandExecution": SHELL, "fileChange": PATCH}

# Вимикаємо все, чого роль не має, ще до хука: інструмента просто немає. Повідомлення «немає такого» дешевше за відмову.
# Лише сталі можливості: через назву, якої ця версія Codex не знає, він не запускається зовсім. Ті, що ще в розробці й типово вимкнені, відхиляє хук.
_OFF = ("apps", "plugins", "image_generation", "browser_use", "browser_use_external", "in_app_browser", "computer_use", "tool_suggest", "goals", "sleep_tool",
        "memories", "view_image")
# Ввід у вже запущену програму хука не кличе й дозволу не питає, тож агент міг би дописувати команди в дозволений процес. Без tty писати
# нікуди. Діє в кожній розмові з Codex, з роллю чи без (AH-341).
NO_TYPING = "features.unified_exec_tty=false"


# Команду, яку людина колись дозволила у власному Codex («python build.py»), він виконує без запиту, хай у якій теці й оболонці. Хук про
# теку й оболонку не знає, тож після згоди людини ставить перед командою порожнє присвоєння: за правилами користувача це вже
# інша команда, і Codex питає про неї сам — з повним рядком запуску й текою, які Mozok звіряє з дозволеним (chat_codex_role.py).
MARK = "$null = 0\n" if os.name == "nt" else "MOZOK_ASKS=1\n"


def known(role: str) -> bool:
    return role in TOOLS


def refusal(role: str, tool: str, plan: bool = False) -> str | None:
    """Чому роль не має інструмента; None — має. plan — режим «план»: файлів не правимо, а команди — лише зі згоди людини."""
    if role not in TOOLS:
        return "Mozok: роль цієї розмови невідома, усі дії заборонено."
    if plan and tool == PATCH:
        return "Mozok: розмова в режимі «план», тож правок не робимо. Опишіть зміни словами."
    if tool.startswith(OWN) or tool in TOOLS[role]:
        return None
    return f"Mozok: роль цієї розмови не має інструмента {tool[:80]}. Виклик не виконано, власника не питали; якщо це потрібно, скажіть йому у відповіді."


def prompt(role: str, words: str) -> str:
    """Слова ролі для агента; «Майстрові» — ще й чим у Codex правити файли: латку командою хук відхилить."""
    return words + (" Edit files only with the apply_patch tool, never through a shell command: the owner has to see the change. Put each shell command in its own call. "
                    "Do not ask for approval in words or with other tools: every shell command and every edit shows the owner a request by itself." if PATCH in TOOLS[role] else "")


def asks(role: str, tool: str) -> bool:
    """Чи питає сам хук. Codex виконує без запиту те, що вважає безпечним, і те, що людина колись дозволила у власному Codex;
    роль питає про кожну команду. Правку питає Codex: лише в його запиті видно зміни файлів, і правил «завжди» на неї немає."""
    return role == "maker" and tool == SHELL


def flags(role: str) -> list[str]:
    off = [*_OFF, *(() if SHELL in TOOLS.get(role, ()) else ("shell_tool",))]
    return [x for f in off for x in ("-c", f"features.{f}=false")] + ["-c", NO_TYPING, "-c", 'web_search="disabled"']


def config(servers) -> dict:
    """Налаштування самої розмови: без підагентів і без чужих серверів MCP — про їхні інструменти роль нічого не знає."""
    return {"agents.enabled": False, **{f"mcp_servers.{name}.enabled": False for name in servers if name != "mozok"}}


def rules(role: str, mode: str) -> tuple[str, str, str]:
    """(пісочниця, коли питати, хто відповідає). Пісочниця завжди лише для читання, але дозволену людиною команду Codex виконує поза нею;
    питає лише той, хто має що виконувати, — і в режимі «план» теж."""
    return "read-only", "untrusted" if role == "maker" else "never", "user"


def item_ok(role: str, item: dict) -> bool:
    """Чи може таке з'явитись у розмові з роллю. Ні — хук не спрацював або його обійшли: далі йти не можна."""
    kind = item.get("type")
    if kind == "mcpToolCall":
        return item.get("server") == "mozok"
    return kind in _TALK or _ACTS.get(kind, "") in TOOLS.get(role, ())

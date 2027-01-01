"""Перший крок майстра: хто допомагатиме — Claude Code чи Codex (AH-190). Досить одного з них під підпискою людини.

Встановлює їх і входить у них людина: Mozok лише відкриває видимий термінал з офіційною командою."""
from __future__ import annotations

from .codex_cli import NO_LOGIN

SOON = 15.0                 # с між запитами до Codex, поки людина входить
NAMES = {"claude": "Claude Code", "codex": "Codex"}
# Встановлення відкриває видимий термінал з офіційною командою: людина бачить, що запускається.
# назва, команда у Windows, команда в Linux; None — вхід: його виконує сам встановлений CLI
TERMINALS: dict[str, tuple[str, str | None, str | None]] = {
    "claude_install": ("Встановлення Claude Code", 'powershell.exe -NoProfile -NoExit -Command "irm https://claude.ai/install.ps1 | iex"',
                       "bash -c 'curl -fsSL https://claude.ai/install.sh | bash; exec bash'"),
    "claude_login": ("Вхід у Claude Code", None, None),
    "codex_install": ("Встановлення Codex", 'powershell.exe -NoProfile -NoExit -ExecutionPolicy ByPass -Command "irm https://chatgpt.com/codex/install.ps1 | iex"',
                      "bash -c 'curl -fsSL https://chatgpt.com/codex/install.sh | sh; exec bash'"),
    "codex_login": ("Вхід у Codex", None, None),
    "bun_install": ("Встановлення Bun", 'powershell.exe -NoProfile -NoExit -Command "irm https://bun.sh/install.ps1 | iex"',
                    "bash -c 'curl -fsSL https://bun.sh/install | bash; exec bash'"),
}


def login_command(what: str, claude: str | None, codex: str | None, windows: bool) -> str | None:
    """Команда входу; None — спершу встановити. На сервері Linux браузера немає: Codex дає код для сторінки в телефоні."""
    if what == "codex_login":
        return codex and f'"{codex}" login' + ("" if windows else " --device-auth")
    return claude and f'"{claude}" auth login'


def codex_state(chats, waiting: bool) -> dict:
    """Чи є Codex і чи ввійшли в нього під підпискою. Відповідає одразу: сам CLI питають у фоні. waiting — людина, можливо,
    саме входить: питаємо частіше. checking — CLI ще не відповів жодного разу: чи ввійшли, невідомо."""
    cli = getattr(chats, "codex", None)
    if cli is None:
        return {"installed": False, "signed_in": False, "checking": False, "note": ""}
    d = cli.describe(SOON) if waiting else cli.describe()
    return {"installed": d["available"], "signed_in": bool(d["available"] and d["ready"]),
            "checking": bool(d["available"] and not d["asked"]), "note": "" if d["problem"] == NO_LOGIN else d["problem"] or ""}   # «увійдіть» поруч каже сама кнопка


def step(claude: dict, codex: dict) -> dict:
    ready = [p for p, v in (("claude", claude), ("codex", codex)) if v["signed_in"]]
    row = {**claude, "codex": codex, "ready": ready}
    if ready:
        return {"state": "done", "detail": " · ".join(f"{NAMES[p]} готовий" for p in ready), **row}
    if codex.get("checking"):
        return {"state": "todo", "detail": "Перевіряю…", **row}
    if claude["installed"] or codex["installed"]:
        return {"state": "todo", "detail": f"{NAMES['claude' if claude['installed'] else 'codex']} встановлено, лишилось увійти", **row}
    return {"state": "todo", "detail": "Агента ще не встановлено", **row}


def choose(claude: dict, codex: dict, wanted: str) -> str | None:
    """Хто вестиме розмову: кого просить людина, якщо він готовий; інакше перший готовий."""
    ready = step(claude, codex)["ready"]
    return wanted if wanted in ready else None if wanted else next(iter(ready), None)


def lost(provider: str, claude: dict, codex: dict) -> bool:
    """Агент цієї розмови вийшов з облікового запису або зник, а інший готовий: далі вона не піде, потрібна нова. Коли CLI лише
    не відповів чи ще не відповів, розмова лишається."""
    mine = codex if provider == "codex" else claude
    return not mine["signed_in"] and not mine.get("checking") and not mine.get("note") and not mine.get("silent") and bool(step(claude, codex)["ready"])


def preflight(claude: dict, codex: dict, by_link: bool = False) -> dict:
    """by_link — CLI стоїть на сервері без браузера: сторінку входу людина відкриває за посиланням із термінала."""
    if claude["signed_in"] or codex["signed_in"]:
        return {"state": "ok", "detail": "Встановлено, вхід виконано"}
    if claude["installed"]:
        return {"state": "info", "detail": "Встановлено, лишилось увійти: це перший крок майстра. " + ("Термінал дасть посилання: відкрийте його у своєму браузері й увійдіть самі." if by_link else
                                                                                                  "У свій обліковий запис Claude ви входите самі, сторінка відкриється в браузері."),
                "fix": {"label": "Увійти", "action": "terminal", "params": {"what": "claude_login"}, "step": "agent"}}
    if codex.get("checking"):
        return {"state": "info", "detail": "Перевіряю…"}
    if codex["installed"]:
        return {"state": "info", "detail": "Codex встановлено, лишилось увійти: це перший крок майстра. У свій обліковий запис ChatGPT ви входите самі.",
                "fix": {"label": "Увійти", "action": "terminal", "params": {"what": "codex_login"}, "step": "agent"}}
    # Нова установка починається саме з цього: це перший крок майстра, а не поломка.
    return {"state": "info", "detail": "Ще не встановлено: це перший крок майстра. Встановлення йде офіційною командою у видимому терміналі й лише після вашого натискання.",
            "fix": {"label": "Відкрити крок", "step": "agent"}}

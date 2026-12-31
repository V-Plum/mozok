"""Запобіжник сесій агентів Mozok: не дати агентові прочитати ключі самого Mozok.

Агент працює під тим самим користувачем Windows, що й ядро, тож файл із токеном власника для нього — звичайний файл.
Із цим токеном можна схвалити власний запит, оминувши людину. Цей хук (PreToolUse, діє в усіх режимах дозволів)
відмовляє викликам інструментів, які адресують такі файли: шлях у полі шляху або в рядку команди.

Це планка від випадкового чи наведеного обходу, а не межа безпеки: шлях, зібраний із частин у власному скрипті,
хук не розпізнає; вкладки Codex, оболонки й власних команд хуків Claude не мають узагалі. Справжня межа —
схвалення, якого агент не може підробити (AH-253).

Запуск: python agent_guard.py [тека стану]   (JSON хука на stdin; відмова — код 2 і пояснення в stderr).
"""
from __future__ import annotations
import json
import re
import sys

# Файли теки стану: ключі, сеанси, а також схвалення й сталі дозволи (запис у них дорівнює схваленню).
STATE_FILES = ("api_token", "agent_token", "agent_links", "web_sessions", "ptyhost", "approvals", "approval_rules")
# Імена, які означають ключ Mozok, де б вони не лежали.
ANY_FILES = ("secrets.local.yaml", "mozok_updater.key")
REASON = ("Mozok: цей файл містить ключі самого застосунку, агентам він недоступний. "
          "Стан дому й дії — через інструменти mozok_*; схвалює власник у вікні.")
# Поля, що несуть адресу файлу або команду. Решта (вміст файлу, шаблон пошуку, текст коментаря, доручення підагентові)
# — просто текст: агент, що править код самого Mozok, має вільно писати «api_token».
PATH_KEYS = frozenset({"file_path", "path", "notebook_path", "cwd", "paths", "file_paths"})
COMMAND_KEYS = frozenset({"command"})
OWN_TOOLS = ("mcp__mozok__", "mcp__mozok_ask__")      # власні інструменти Mozok ключів не віддають

_SEP = re.compile(r"[\\/]+")
_names = "|".join(re.escape(n) for n in STATE_FILES)
_ANY = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(n) for n in ANY_FILES) + r")(?![\w-])")
_IN_STATE = re.compile(rf"(?:^|/)state/(?:{_names})(?:\.\w+)*$")          # …/state/api_token, …/state/approvals.tmp
_BARE = re.compile(rf"^(?:\./)?(?:{_names})(?:\.(?:json|tmp))?$")          # сама назва: робоча тека може бути текою стану
_CHATS = re.compile(r"(?:^|/)state/agent_chats(?:/[^/]*)?$")              # тека ключів містків і файли просто в ній
_SETTINGS = re.compile(r"(?:^|/)state/agents/[^/]*\.settings\.json$")     # файл хуків самої сесії
_WILD = re.compile(r"(?:^|/)state/[^/]*[*?\[][^/]*$")                     # state/*, state/api_tok*
_STATE_WORD = re.compile(r"(?<![\w-])state(?![\w-])")
_TOKEN = re.compile(r"[^\s\"'`;|&()<>=,]+")


def _norm(text: str) -> str:
    return _SEP.sub("/", text.strip().lower()).rstrip("/")


def _path_blocked(path: str, state_dir: str = "", bare: bool = True) -> bool:
    t = _norm(path)
    if not t:
        return False
    if _ANY.search(t) or _IN_STATE.search(t) or _CHATS.search(t) or _SETTINGS.search(t) or _WILD.search(t):
        return True
    if state_dir and t == state_dir:        # пошук чи перелік по всій теці стану віддав би й ключі
        return True
    return bare and bool(_BARE.match(t))


def _command_blocked(command: str, state_dir: str = "") -> bool:
    # Назва ключа як слово в команді (пошук по коду, текст коміту) — не адреса. Адресою вона стає зі шляхом
    # перед нею або коли команда працює в теці стану.
    in_state = bool(_STATE_WORD.search(_SEP.sub("/", command.lower())))
    return any(_path_blocked(tok, state_dir, bare=in_state) for tok in _TOKEN.findall(command))


def _fields(value, key="", depth=0):
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, dict) and depth < 8:
        for k, v in value.items():
            yield from _fields(v, str(k), depth + 1)
    elif isinstance(value, (list, tuple)) and depth < 8:
        for v in value:
            yield from _fields(v, key, depth + 1)


def blocked(tool_input, state_dir: str = "") -> bool:
    """Чи адресує виклик інструмента файл із ключами Mozok (поле шляху або рядок команди)."""
    state_dir = _norm(state_dir)
    for key, text in _fields(tool_input):
        if key in PATH_KEYS and _path_blocked(text, state_dir):
            return True
        if key in COMMAND_KEYS and _command_blocked(text, state_dir):
            return True
    return False


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    except ValueError:
        return 0                       # незрозумілий вхід — не заважати роботі; хук не єдиний рубіж
    if not isinstance(event, dict) or str(event.get("tool_name", "")).startswith(OWN_TOOLS):
        return 0
    if blocked(event.get("tool_input"), argv[0] if argv else ""):
        sys.stderr.buffer.write(REASON.encode("utf-8"))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

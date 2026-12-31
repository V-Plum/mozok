"""Запобіжник сесій агентів Mozok: не дати агентові прочитати ключі самого Mozok.

Агент працює під тим самим користувачем Windows, що й ядро, тож файл із токеном власника для нього — звичайний файл.
Із цим токеном можна схвалити власний запит, оминувши людину. Цей хук (PreToolUse, діє в усіх режимах дозволів)
відмовляє викликам інструментів, які адресують такі файли: шлях у полі шляху або в рядку команди. Шляхи рахуються
від робочої теки сесії й звіряються зі справжньою текою стану Mozok, тому чужі теки `state` хук не чіпає.

Це планка від випадкового чи наведеного обходу, а не межа безпеки: шлях, зібраний із частин у власному скрипті,
змінну оточення чи архівування теки рівнем вище хук не розпізнає; вкладки Codex, оболонки й власних команд хуків
Claude не мають узагалі. Справжня межа — схвалення, якого агент не може підробити (AH-253).

Доручення (AH-244) запускають хук ще й з `--errand <тека>`: тоді він відмовляє правкам файлів поза текою доручення
і командам, що звертаються до Mozok повз його інструменти. Хук спрацьовує й там, де CLI дозволу не питає (власні
правила «allow» користувача), тому перевірка теки живе тут, а не лише у відповіді на запит дозволу. Команда оболонки,
яка пише файл сама (python, перенаправлення), лишається поза цією перевіркою — це та сама планка, не межа.

Запуск: python agent_guard.py <тека стану> [--errand <тека в base64>]   (JSON хука на stdin; відмова — код 2 і пояснення в stderr).
"""
from __future__ import annotations
import base64
import fnmatch
import json
import os
import pathlib
import posixpath
import re
import sys

# Файли теки стану: ключі, сеанси, а також схвалення й сталі дозволи (запис у них дорівнює схваленню).
STATE_FILES = ("api_token", "agent_token", "agent_links", "web_sessions", "ptyhost", "approvals", "approval_rules", "open_read_until", "ha_protected", "plugins")
# Імена, які означають ключ Mozok, де б вони не лежали.
ANY_FILES = ("secrets.local.yaml", "mozok_updater.key")
REASON = ("Mozok: цей файл містить ключі самого застосунку, агентам він недоступний. "
          "Стан дому й дії — через інструменти mozok_*; схвалює власник у вікні.")
# Поля, що несуть адресу файлу або команду. Решта (вміст файлу, шаблон пошуку, текст коментаря, доручення підагентові)
# — просто текст: агент, що править код самого Mozok, має вільно писати «api_token».
PATH_KEYS = frozenset({"file_path", "path", "notebook_path", "cwd", "paths", "file_paths"})
COMMAND_KEYS = frozenset({"command"})
WRITERS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
OWN_TOOLS = ("mcp__mozok__", "mcp__mozok_ask__")      # власні інструменти Mozok ключів не віддають

ERRAND_MARK = "Mozok: доручення "            # з цього починається кожна відмова дорученню: за ним ядро лишає запис у стрічці
ERRAND_FILES = "Mozok: доручення править файли лише у своїй теці ({root}). Цю правку не виконано; якщо вона потрібна, напишіть про це у відповіді."
ERRAND_DOOR = ("Mozok: доручення звертається до Mozok лише через свої інструменти mozok_*: "
               "сервер MCP, місток і адреси ядра з командного рядка йому недоступні.")
# Двері до ядра повз інструменти доручення: звідти виклик прийшов би як від звичайного агента, з усіма сталими дозволами.
_DOORS = re.compile(r"mcp_server|mcp_bridge|(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?/(?:api/(?:agent|v1)|mcp)\b|:(?:8787|8788|8791)\b|\bmozok(?:\.exe)?\S?\s+mcp\b|mozok_chat", re.I)

_TOKEN = re.compile(r"[^\s\"'`;|&()<>=,]+")
_CD = frozenset({"cd", "pushd", "chdir", "set-location", "sl", "push-location"})
_WILD = re.compile(r"[*?\[{]")
_SELF = posixpath.normpath(str(pathlib.Path(__file__).resolve()).replace("\\", "/").lower())


def _resolve(text: str, cwd: str = "") -> str:
    """Шлях, як його побачить Windows: від робочої теки, без «..», крапок у кінці назв і потоків NTFS; малими літерами."""
    t = text.strip().strip("\"'").replace("\\", "/").lower()
    if not t:
        return ""
    m = re.match(r"^/([a-z])(?=/|$)", t)                 # Git Bash: /c/aihome → c:/aihome
    if m:
        t = m.group(1) + ":" + (t[2:] or "/")
    if not re.match(r"^(?:[a-z]:)?/", t) and not re.match(r"^[a-z]:", t):
        t = (cwd.rstrip("/") + "/" + t) if cwd else t
    t = re.sub(r"\{[^{}/]*\}", "*", t)                   # {a,b} оболонки — як будь-яка назва
    parts = posixpath.normpath(t).split("/")
    keep = [parts[0]] + [re.sub(r"(?<=.):.*$", "", p).rstrip(". ") or p for p in parts[1:]]
    return "/".join(keep)


def _samples(state: str) -> list[str]:
    files = [f"{state}/{n}{ext}" for n in STATE_FILES for ext in ("", ".json", ".tmp")]
    return files + [f"{state}/agent_chats", f"{state}/agent_chats/x.mcp.json", f"{state}/agent_chats/guard.settings.json",
                    f"{state}/agents/x.settings.json"] + [f"{state}/{n}" for n in ANY_FILES]


def _hit(path: str, state: str, writer: bool = False) -> bool:
    """Чи веде розв'язаний шлях (або шаблон) до ключів."""
    if not path:
        return False
    name = path.rsplit("/", 1)[-1]
    if _WILD.search(path):
        # Шаблон: чи підпадає під нього хоч один із файлів, які бережемо (зірочка тут перетинає й теки — із запасом).
        if any(fnmatch.fnmatchcase(n, name) for n in ANY_FILES):
            return True
        return bool(state) and (fnmatch.fnmatchcase(state, path) or any(fnmatch.fnmatchcase(s, path) for s in _samples(state)))
    if name in ANY_FILES or (writer and path == _SELF):
        return True
    if not state or not (path == state or path.startswith(state + "/")):
        return False
    rel = path[len(state) + 1:].split("/") if path != state else []
    if not rel:                                            # уся тека стану: пошук чи перелік віддав би й ключі
        return True
    if rel[0].split(".", 1)[0] in STATE_FILES and len(rel) == 1:
        return True
    if rel[0] == "agent_chats":                            # ключі містків лежать просто в теці; вкладення старих розмов — глибше
        return len(rel) <= 2
    return rel[0] == "agents" and len(rel) == 2 and rel[1].endswith(".settings.json")


def _command_hit(command: str, state: str, cwd: str) -> bool:
    here, moving = cwd, False
    command = re.sub(r"\{[^{}\s/\\]*\}", "*", command)     # {a,b} оболонки — як будь-яка назва (до поділу за комами)
    for tok in _TOKEN.findall(command):
        if moving:                                         # «cd тека»: решта команди працює вже там
            moving = False
            if not tok.startswith("-") and not tok.startswith("/d"):
                here = _resolve(tok, here)
                if _hit(here, state):
                    return True
                continue
        if tok.lower() in _CD:
            moving = True
            continue
        # Назва ключа як слово (пошук по коду, текст коміту) адресою не стає: шлях до неї має справді вести в теку стану.
        if _hit(_resolve(tok, here), state):
            return True
    return False


def _walk(value, key="", depth=0):
    if isinstance(value, dict) and depth < 8:
        yield "", value
        for k, v in value.items():
            yield from _walk(v, str(k), depth + 1)
    elif isinstance(value, (list, tuple)) and depth < 8:
        for v in value:
            yield from _walk(v, key, depth + 1)
    elif isinstance(value, str):
        yield key, value


def blocked(tool_input, state_dir: str = "", cwd: str = "", tool: str = "") -> bool:
    """Чи адресує виклик інструмента файл із ключами Mozok (поле шляху, шаблон файлів або рядок команди)."""
    state, cwd, writer = _resolve(state_dir), _resolve(cwd), tool in WRITERS
    for key, value in _walk(tool_input):
        if isinstance(value, dict):
            glob = value.get("glob")                       # Grep/Glob: шаблон файлів відносно теки пошуку
            if isinstance(glob, str) and glob.strip():
                base = _resolve(value["path"], cwd) if isinstance(value.get("path"), str) and value["path"].strip() else cwd
                pat = _resolve(glob, base)
                if _hit(pat, state) or (state and any(fnmatch.fnmatchcase(s, pat) or fnmatch.fnmatchcase(s, base + "/*/" + glob.lower().replace("\\", "/"))
                                                      for s in _samples(state))):
                    return True
        elif key in PATH_KEYS and _hit(_resolve(value, cwd), state, writer):
            return True
        elif key in COMMAND_KEYS and _command_hit(value, state, cwd):
            return True
    return False


def inside(path: str, root: str) -> bool:
    """Чи лежить шлях (відносний — від root) у теці root; посилання розгортаються. Незрозумілий шлях — ні."""
    try:
        r = os.path.normcase(os.path.realpath(root))
        return os.path.commonpath([os.path.normcase(os.path.realpath(os.path.join(root, path))), r]) == r
    except (ValueError, OSError, TypeError):
        return False


def errand_refusal(tool: str, tool_input, root: str) -> str | None:
    """Чому доручення не може зробити цей виклик (None — може)."""
    data = tool_input if isinstance(tool_input, dict) else {}
    if tool in WRITERS:
        path = data.get("file_path") or data.get("notebook_path")
        if not root or not isinstance(path, str) or not path.strip() or not inside(path, root):
            return ERRAND_FILES.format(root=root)
    command = data.get("command")
    if isinstance(command, str) and _DOORS.search(command):
        return ERRAND_DOOR
    return None


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    except ValueError:
        return 0                       # незрозумілий вхід — не заважати роботі; хук не єдиний рубіж
    tool = str(event.get("tool_name", "")) if isinstance(event, dict) else ""
    if not isinstance(event, dict) or tool.startswith(OWN_TOOLS):
        return 0
    cwd = event.get("cwd") if isinstance(event.get("cwd"), str) else ""
    if "--errand" in argv[1:]:
        # Тека приходить у base64: шлях із пробілами, «$», «%» чи \\сервер не має залежати від оболонки, якою CLI запускає хук.
        try:
            root = base64.urlsafe_b64decode(argv[argv.index("--errand", 1) + 1].encode("ascii")).decode("utf-8")
        except (IndexError, ValueError):
            root = ""                    # теку не розібрати — правок немає взагалі
        why = errand_refusal(tool, event.get("tool_input"), root)
        if why:
            sys.stderr.buffer.write(why.encode("utf-8"))
            return 2
    if blocked(event.get("tool_input"), argv[0] if argv else "", cwd, tool):
        sys.stderr.buffer.write(REASON.encode("utf-8"))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

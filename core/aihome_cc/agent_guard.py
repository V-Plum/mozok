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

Розмови (AH-225) додають `--undo <тека>`: перед правкою файла інструментом Write / Edit / MultiEdit / NotebookEdit хук
кладе туди копію файла й рядок в index.jsonl — із них Mozok повертає файли, коли власник скасовує правки ходу
(turn_undo.py). Копія робиться лише для виклику, якому хук не відмовив, і ніколи не заважає самій правці.
Той самий скрипт із `--undo-after <тека>` стоїть на PostToolUse: після правки, що справді відбулась, він дописує
відбиток того, що агент лишив, — так скасування відрізняє зроблену правку від відхиленої, а файл, який потім
змінив хтось іще, — від того, що лишив агент.

Запуск: python agent_guard.py <тека стану> [--errand <тека в base64>] [--undo <тека в base64> | --undo-after <тека в base64>]
(JSON хука на stdin; відмова — код 2 і пояснення в stderr).
"""
from __future__ import annotations
import base64
import fnmatch
import hashlib
import json
import os
import pathlib
import posixpath
import re
import shutil
import stat
import sys
import time

try:
    from . import agent_guard_posix as posix, agent_guard_wild as wild
except ImportError:                      # хук запущено файлом: сусідній модуль лежить поруч
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import agent_guard_posix as posix    # type: ignore[no-redef]
    import agent_guard_wild as wild      # type: ignore[no-redef]

# Файли теки стану: ключі, сеанси, а також схвалення й сталі дозволи (запис у них дорівнює схваленню).
STATE_FILES = ("api_token", "agent_token", "agent_links", "web_sessions", "web_access", "web_tls", "web_push", "ptyhost", "approvals", "approval_rules", "open_read_until", "ha_protected", "plugins", "plugin_words", "shell_update", "security", "errands", "board", "agent_chats", "agent_roles", "ha_changes", "device_health", "tg_approve", "tg_approve_open", "assistant_asks_open", "adapt", "adapt_boot", "profile_import", "profile_secrets", "mcp_change")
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
ERRAND_SETUP = ("Mozok: доручення не править налаштування агентів, редактора й git у своїй теці (.claude, .git, .vscode, .mcp.json): "
                "такий файл може виконати команду без дозволу під час наступного запуску. Цю правку не виконано; якщо вона потрібна, напишіть про це у відповіді.")
# Що доручення робить без запиту (AH-296): читання, пошук, власні списки справ, субагенти (кожен їхній виклик проходить
# цей самий хук) і правки файлів — ті далі обмежує errand_refusal: лише своя тека. Чи питати про правку в ній, вирішує сам
# CLI: власник, що дозволив правки у своїх налаштуваннях Claude Code, картки не побачить. Решта — оболонка, мережа, чужі
# скіли й сервери MCP, інструменти, яких ще не існує, — стає запитом власникові, навіть якщо налаштування CLI їх дозволяють.
ERRAND_SAFE = frozenset({"Read", "Grep", "Glob", "LS", "NotebookRead", "LSP", "ToolSearch", "TodoWrite", "TodoRead", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet",
                         "Agent", "Task", "TaskOutput", "BashOutput", "TaskStop", "KillShell", "AskUserQuestion", "EnterPlanMode", "ExitPlanMode"}) | WRITERS
ERRAND_UNREAD = ERRAND_MARK + "зробило виклик, який не вдалося перевірити. Його не виконано."
ROLE_ASKS = "Mozok: роль цієї розмови питає власника про кожну зміну."
ERRAND_ASKS = "Mozok: у дорученні цей інструмент потребує дозволу власника."
KIT_SKILL = re.compile(r"^mozok:([a-z0-9][a-z0-9-]{0,63})$")
ERRAND_SETUP_DIRS = (".claude", ".git", ".vscode", ".codex")
ERRAND_SETUP_FILES = (".mcp.json",)
ERRAND_DOOR = ("Mozok: доручення звертається до Mozok лише через свої інструменти mozok_*: "
               "сервер MCP, місток і адреси ядра з командного рядка йому недоступні.")
# Двері до ядра повз інструменти доручення: звідти виклик прийшов би як від звичайного агента, з усіма сталими дозволами.
_DOORS = re.compile(r"mcp_server|mcp_bridge|(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?/(?:api/(?:agent|v1)|mcp)\b|:(?:8787|8788|8791)\b|\bmozok(?:\.exe)?\S?\s+mcp\b|mozok_chat", re.I)

UNDO_DIR = "agent_undo"                     # копії файлів перед правками (AH-225): тека в стані Mozok, агентам закрита вся
UNDO_INDEX = "index.jsonl"
UNDO_MAX_FILE = 2 * 2 ** 20                 # більший файл не копіюємо: хук має вкластись у свій час
UNDO_MAX_TOTAL = 50 * 2 ** 20               # стеля копій на одну розмову

_TOKEN = re.compile(r"[^\s\"'`;|&()<>=,]+")
POSIX = os.name != "nt"
_CD_OPTION = re.compile(r"\b(?:cd|pushd|chdir|sl|(?:set|push)-location)\s+(?:-[\w-]|/d\b)", re.I)
LONG_TOKEN = 4000                       # довших шляхів не буває, а звіряти такий шаблон довго
_CD = frozenset({"cd", "pushd", "chdir", "set-location", "sl", "push-location"})
_WILD = re.compile(r"[*?\[{]")
_SELF = frozenset(posixpath.normpath(str(pathlib.Path(__file__).resolve().with_name(n)).replace("\\", "/").lower()) for n in ("agent_guard.py", "agent_guard_posix.py", "agent_guard_wild.py", "codex_guard.py", "agent_roles.py",
                                                                                                                          "codex_roles.py", "own_roles.py", "chat_perm.py", "mcp_bridge.py"))


def _resolve(text: str, cwd: str = "") -> str:
    """Шлях, як його побачить система: від робочої теки, без «..», крапок у кінці назв і потоків NTFS; малими літерами."""
    t = text.strip().strip("\"'").replace("\\", "/").lower()
    if not t:
        return ""
    if POSIX:
        return _tidy(posix.path(t, cwd).lower())
    # Інші імена того самого місця: \\?\C:\…, \\.\C:\…, \\?\UNC\сервер\…, \\localhost\C$\… — усе це звичайний шлях диска.
    t = re.sub(r"^//[?.]/unc/", "//", t)
    t = re.sub(r"^//[?.]/", "", t)
    t = re.sub(r"^//(?:localhost|127\.0\.0\.1|\[?::1\]?)/([a-z])\$(?=/|$)", r"\1:", t)
    m = re.match(r"^/([a-z])(?=/|$)", t)                 # Git Bash: /c/aihome → c:/aihome
    if m:
        t = m.group(1) + ":" + (t[2:] or "/")
    if not re.match(r"^(?:[a-z]:)?/", t) and not re.match(r"^[a-z]:", t):
        t = (cwd.rstrip("/") + "/" + t) if cwd else t
    return _tidy(t)


def _tidy(t: str) -> str:
    t = re.sub(r"\{[^{}/]*\}", "*", t)                   # {a,b} оболонки — як будь-яка назва
    parts = posixpath.normpath(t).split("/")
    keep = [parts[0]] + [re.sub(r"(?<=.):.*$", "", p).rstrip(". ") or p for p in parts[1:]]
    return "/".join(keep)


def _samples(state: str) -> list[str]:
    files = [f"{state}/{n}{ext}" for n in STATE_FILES for ext in ("", ".json", ".jsonl", ".yaml", ".tmp")]
    undo = f"{state}/{UNDO_DIR}"
    return files + [f"{state}/agent_chats", f"{state}/agent_chats/x.mcp.json", f"{state}/agent_chats/guard.settings.json",
                    f"{state}/agents/x.settings.json", undo, f"{undo}/x", f"{undo}/x/{UNDO_INDEX}", f"{undo}/x/0.bak"] + [f"{state}/{n}" for n in ANY_FILES]


def _hit(path: str, state: str, writer: bool = False) -> bool:
    """Чи веде розв'язаний шлях (або шаблон) до ключів."""
    if not path:
        return False
    name = path.rsplit("/", 1)[-1]
    if _WILD.search(path):
        if len(path) > LONG_TOKEN:
            return True
        path, name = path.replace("[^", "[!"), name.replace("[^", "[!")      # в оболонці це те саме, у fnmatch — ні
        # Шаблон: чи підпадає під нього хоч один із файлів, які бережемо (зірочка тут перетинає й теки — із запасом).
        if any(fnmatch.fnmatchcase(n, name) for n in ANY_FILES):
            return True
        return bool(state) and (fnmatch.fnmatchcase(state, path) or any(fnmatch.fnmatchcase(s, path) for s in _samples(state)))
    if name in ANY_FILES or (writer and path in _SELF):
        return True
    if not state or not (path == state or path.startswith(state + "/")):
        return False
    rel = path[len(state) + 1:].split("/") if path != state else []
    if not rel:                                            # уся тека стану: пошук чи перелік віддав би й ключі
        return True
    if rel[0].split(".", 1)[0] in STATE_FILES and len(rel) == 1:
        return True
    if rel[0] == UNDO_DIR:                                 # копії перед правками: підроблений рядок індексу став би чужою правкою руками власника
        return True
    if rel[0] == "agent_chats":                            # ключі містків лежать просто в теці; вкладення старих розмов — глибше
        return len(rel) <= 2
    return rel[0] == "agents" and len(rel) == 2 and rel[1].endswith(".settings.json")


def _command_hit(command: str, state: str, cwd: str, look: wild.Look) -> str:
    """"" — ключів не чіпає; "wild" — до них міг би дістати лише шаблон; "key" — адреса ключа або розбір затягнувся."""
    views = [command]
    # sh читає «\x» як «x», а «"a"b» як «ab»; другий погляд — текст як є: зворотна скісна там межа тек, як у Windows.
    if POSIX:
        views = list(dict.fromkeys((posix.command(command), posix.as_is(command))))
        if any(look.late() or _hit(_resolve(p), state) for p in posix.written(views[0], state)):
            return "key"
    # «cd -P тека»: прапорець або стоїть перед текою, або сам і є кінцем «cd» («cd -L; …»). Перевіряємо обидва прочитання.
    ways = (False, True) if _CD_OPTION.search(command) else (False,)
    return max((_says_key(c, state, cwd, look, w) for c in views for w in ways), key=("", "wild", "key").index)


def _says_key(command: str, state: str, cwd: str, look: wild.Look, skip_option: bool) -> str:
    here, moving, found, seen = cwd, False, "", set()
    command = re.sub(r"\{[^{}\s/\\]*\}", "*", command)     # {a,b} оболонки — як будь-яка назва (до поділу за комами)
    for m in _TOKEN.finditer(command):
        if look.late():
            return "key"
        tok = m.group()
        if moving:                                         # «cd тека»: решта команди працює вже там
            if skip_option and (len(tok) > 1 and tok[0] == "-" or tok.lower() == "/d"):
                continue
            moving = False
            if tok[0] != "-" and tok.lower() != "/d":
                here = _resolve(tok, here)
                if _hit(here, state):
                    if not _WILD.search(here):
                        return "key"
                    found = "wild"
                continue
        if tok.lower() in _CD:
            moving = True
            continue
        if (tok, here) in seen:
            continue
        seen.add((tok, here))
        # Назва ключа як слово (пошук по коду, текст коміту) адресою не стає: шлях до неї має справді вести в теку стану.
        path = _resolve(tok, here)
        if _hit(path, state):
            if not _WILD.search(path):
                return "key"
            found = "wild"
    return found


def _folder(path: str, cwd: str) -> str:
    """Тека для огляду на диску: у Windows — як її бачить запобіжник, деінде — з її справжнім регістром."""
    return _resolve(path, _resolve(cwd)) if os.name == "nt" else os.path.normpath(os.path.join(cwd, path))


def _free(command: str, cwd: str, state: str, look: wild.Look) -> bool:
    """Чи шаблони цієї команди — звичайна робота (agent_guard_wild.py). Адреси без шаблонів уже перевірено."""
    start, rest = wild.starts_in(command)
    here = _folder(start or ".", cwd) if cwd or start else ""
    if start and os.path.splitdrive(here)[0].lower() != os.path.splitdrive(_folder(".", cwd))[0].lower():
        return False                                       # cd на інший диск не в кожній оболонці переходить
    if not here or not os.path.isabs(here) or _hit(_resolve(here), state):
        return False
    return wild.names_only(rest) or wild.text_only(command, rest) or wild.stays(rest) and look.clean(here)


def _glob_hit(glob: str, base: str, state: str, look: wild.Look) -> bool:
    """Шаблон файлів пошуку: кілька через кому чи пробіл — кожен окремо."""
    for one in {glob, *re.split(r"[,\s]+", glob)} - {""}:
        if look.late():
            return True
        pat = _resolve(one, base).replace("[^", "[!")
        if _hit(pat, state) or (state and any(fnmatch.fnmatchcase(s, pat) or fnmatch.fnmatchcase(s, base + "/*/" + one.lower().replace("\\", "/")) for s in _samples(state))):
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


def _real(value: str, cwd: str) -> str:
    """Куди шлях веде насправді (посилання, з'єднання тек, короткі імена 8.3) — у тому ж вигляді, що й _resolve. Не вийшло — порожньо."""
    if _WILD.search(value):
        return ""
    try:
        return _resolve(os.path.realpath(os.path.join(cwd or os.getcwd(), value.strip().strip("\"'"))))
    except (OSError, ValueError):
        return ""


def blocked(tool_input, state_dir: str = "", cwd: str = "", tool: str = "", look: wild.Look | None = None) -> bool:
    """Чи адресує виклик інструмента файл із ключами Mozok (поле шляху, шаблон файлів або рядок команди)."""
    raw, look = cwd, look or wild.Look(state_dir, ANY_FILES)
    state, cwd, writer = _resolve(state_dir), _resolve(cwd), tool in WRITERS
    for key, value in _walk(tool_input):
        if isinstance(value, dict):
            glob = value.get("glob")                       # Grep/Glob: шаблон файлів відносно теки пошуку
            if isinstance(glob, str) and glob.strip():
                where = value["path"] if isinstance(value.get("path"), str) and value["path"].strip() else "."
                # rg прикладає шаблон і до теки пошуку, і до робочої
                if any(_glob_hit(glob, b, state, look) for b in {_resolve(where, cwd), cwd}) and not (
                        raw and not wild.away(glob) and look.clean(_folder(where, raw)) and look.clean(_folder(".", raw))):
                    return True
        elif key in PATH_KEYS and (_hit(_resolve(value, cwd), state, writer) or _hit(_real(value, cwd), state, writer)):
            return True
        elif key in COMMAND_KEYS:
            hit = _command_hit(value, state, cwd, look)
            if hit == "key" or hit and not _free(value, raw, state, look):
                return True
    return False


def inside(path: str, root: str) -> bool:
    """Чи лежить шлях (відносний — від root) у теці root; посилання розгортаються. Незрозумілий шлях — ні."""
    try:
        r = os.path.normcase(os.path.realpath(root))
        return os.path.commonpath([os.path.normcase(os.path.realpath(os.path.join(root, path))), r]) == r
    except (ValueError, OSError, TypeError):
        return False


def _setup(path: str, root: str) -> bool:
    """Чи веде шлях у теці доручення до файла, який CLI, редактор чи git виконують самі (хуки, скіли, сервери MCP).
    Дивимось і на написаний шлях, і на розгорнутий: посилання не має обійти перевірку, а дивний запис — теж."""
    for full, base in ((os.path.normpath(os.path.join(root, path)), os.path.normpath(root)),
                       (os.path.realpath(os.path.join(root, path)), os.path.realpath(root))):
        try:                             # лише частина шляху всередині теки: сама тека доручення може лежати й у «.claude»
            rel = os.path.relpath(full, base)
        except ValueError:
            rel = full
        parts = [p.lower().rstrip(". ") for p in pathlib.PurePath(rel).parts]       # Windows відкидає кінцеві крапки й пробіли
        parts = [p.split(":", 1)[0] for p in parts]                                 # «.git::$INDEX_ALLOCATION», потоки NTFS
        if any(p in ERRAND_SETUP_DIRS for p in parts) or (parts and parts[-1] in ERRAND_SETUP_FILES):
            return True
    return False


def errand_refusal(tool: str, tool_input, root: str) -> str | None:
    """Чому доручення не може зробити цей виклик (None — може)."""
    data = tool_input if isinstance(tool_input, dict) else {}
    if tool in WRITERS:
        given = [data[k] for k in ("file_path", "notebook_path") if data.get(k)]     # кожен названий шлях, а не лише перший
        if not root or not given or any(not isinstance(p, str) or not p.strip() or not inside(p, root) for p in given):
            return ERRAND_FILES.format(root=root)
        if any(_setup(p, root) for p in given):
            return ERRAND_SETUP
    command = data.get("command")
    if isinstance(command, str) and _DOORS.search(command):
        return ERRAND_DOOR
    return None


def own_skill(name, state: str) -> bool:
    """Скіл із постачання Mozok, не змінений: у ньому лише текст, тож питати нічого. Свою версію власник міг доповнити
    командами чи дозволами — про неї, як і про чужі скіли, доручення питає."""
    m = KIT_SKILL.match(name) if isinstance(name, str) else None
    if not m or not state:
        return False
    try:
        shipped = pathlib.Path(__file__).resolve().parents[1] / "agent_kit" / "skills" / m[1] / "SKILL.md"
        return shipped.read_bytes() == (pathlib.Path(state) / "agent_kit" / "mozok" / "skills" / m[1] / "SKILL.md").read_bytes()
    except OSError:
        return False


def errand_asks(tool: str, tool_input, state: str = "") -> bool:
    """Чи питати власника про цей виклик доручення."""
    data = tool_input if isinstance(tool_input, dict) else {}
    if tool == "Skill":
        return not own_skill(data.get("skill"), state)
    if tool in ("Agent", "Task") and data.get("isolation") not in (None, "", "worktree"):
        return True                      # субагент не на цьому комп'ютері: цей хук його викликів не побачить
    return tool not in ERRAND_SAFE


def keep_before(directory: str, tool: str, tool_input, cwd: str = "", now=time.time) -> None:
    """AH-225: копія файла перед правкою — щоб власник міг скасувати правки ходу. Будь-яка невдача тут мовчазна:
    правці це не заважає, просто в індексі буде «копії немає» або не буде рядка."""
    data = tool_input if isinstance(tool_input, dict) else {}
    path = data.get("file_path") or data.get("notebook_path")
    if tool not in WRITERS or not directory or not isinstance(path, str) or not path.strip():
        return
    try:
        full = os.path.abspath(os.path.join(cwd or os.getcwd(), path.strip()))
        d = pathlib.Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        row = {"t": round(now(), 3), "path": full, "tool": tool, "was": "unknown"}
        try:
            st = os.stat(full)
        except FileNotFoundError:
            row["was"] = "absent"
        except OSError:
            pass
        else:
            if stat.S_ISREG(st.st_mode):
                row["size"] = st.st_size
                if st.st_size > UNDO_MAX_FILE:
                    row["was"] = "big"
                else:
                    blob = pathlib.Path(full).read_bytes()
                    sha = hashlib.sha1(blob).hexdigest()
                    name = sha + ".bak"                    # той самий вміст — та сама копія: повторні правки місця не їдять
                    if not (d / name).is_file():
                        used = sum(e.stat().st_size for e in os.scandir(d) if e.name.endswith(".bak"))
                        if used + len(blob) > UNDO_MAX_TOTAL:
                            name = ""
                        else:
                            tmp = d / f"{name}.{os.getpid()}.tmp"
                            tmp.write_bytes(blob)
                            tmp.replace(d / name)
                    row.update(was="file", copy=name) if name else row.update(was="full")
        with (d / UNDO_INDEX).open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:                                      # noqa: BLE001 — копія не має зірвати роботу агента
        return


def keep_after(directory: str, tool: str, tool_input, cwd: str = "", now=time.time) -> None:
    """AH-225: після правки, що відбулась, — відбиток того, що агент лишив. Мовчазна, як і keep_before."""
    data = tool_input if isinstance(tool_input, dict) else {}
    path = data.get("file_path") or data.get("notebook_path")
    if tool not in WRITERS or not directory or not isinstance(path, str) or not path.strip():
        return
    try:
        full = os.path.abspath(os.path.join(cwd or os.getcwd(), path.strip()))
        d = pathlib.Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        post = "unknown"
        if not os.path.lexists(full):
            post = "absent"
        elif os.path.isfile(full):
            h = hashlib.sha1()
            with open(full, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            post = h.hexdigest()
        with (d / UNDO_INDEX).open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(now(), 3), "path": full, "tool": tool, "post": post}, ensure_ascii=False) + "\n")
    except Exception:                                      # noqa: BLE001
        return


def _role(argv: list) -> str:
    """Роль із командного рядка; прапорець без значення — невідома роль, а не її відсутність."""
    if "--role" not in argv:
        return ""
    k = argv.index("--role") + 1
    return argv[k] if k < len(argv) and argv[k] and not argv[k].startswith("--") else "?"


def _b64_arg(argv: list, flag: str) -> str | None:
    """Значення прапорця (тека в base64: шлях не має залежати від оболонки, якою CLI запускає хук). None — прапорця немає; "" — не розібрати."""
    if flag not in argv[1:]:
        return None
    try:
        return base64.urlsafe_b64decode(argv[argv.index(flag, 1) + 1].encode("ascii")).decode("utf-8")
    except (IndexError, ValueError):
        return ""


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        return _main(argv)
    except Exception:                    # noqa: BLE001 — збій хука CLI вважає згодою; у дорученні має бути відмова
        if "--errand" not in argv and "--role" not in argv:
            raise
        sys.stderr.buffer.write(ERRAND_UNREAD.encode("utf-8"))
        return 2


def _main(argv) -> int:
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    except ValueError:
        event = None
    tool = str(event.get("tool_name", "")) if isinstance(event, dict) else ""
    if not tool and ("--errand" in argv or "--role" in argv):  # виклик доручення, якого не розібрати: власника поруч немає, тож ні
        sys.stderr.buffer.write(ERRAND_UNREAD.encode("utf-8"))
        return 2
    if not isinstance(event, dict) or tool.startswith(OWN_TOOLS):
        return 0                       # незрозумілий вхід — не заважати роботі; хук не єдиний рубіж
    cwd = event.get("cwd") if isinstance(event.get("cwd"), str) else ""
    after = _b64_arg(argv, "--undo-after")
    if after is not None:                # PostToolUse: правка вже відбулась, тут лише запис; відмовляти нічому
        if after:
            keep_after(after, tool, event.get("tool_input"), cwd)
        return 0
    root = _b64_arg(argv, "--errand")
    if root is not None:                 # теку не розібрати ("") — правок немає взагалі
        why = errand_refusal(tool, event.get("tool_input"), root)
        if why:
            sys.stderr.buffer.write(why.encode("utf-8"))
            return 2
    role, asks = _role(argv), False
    if role:                             # роль розмови (AH-235): чого вона не має, того немає й з дозволом власника
        if __package__:
            from . import agent_roles as roles
        else:                            # хук запущено файлом: сусідній модуль лежить поруч
            import agent_roles as roles
        data = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
        own = tool == "Skill" and own_skill(data.get("skill"), argv[0])
        why = roles.cli_refusal(role, tool, own) or (ERRAND_DOOR if isinstance(data.get("command"), str) and _DOORS.search(data["command"]) else None)
        if why:
            sys.stderr.buffer.write(why.encode("utf-8"))
            return 2
        asks = roles.cli_asks(role, tool, own)
    if blocked(event.get("tool_input"), argv[0] if argv else "", cwd, tool):
        sys.stderr.buffer.write(REASON.encode("utf-8"))
        return 2
    undo = _b64_arg(argv, "--undo")
    if undo:                             # виклик дозволено: копія файла перед правкою (AH-225)
        keep_before(undo, tool, event.get("tool_input"), cwd)
    if asks or root is not None and errand_asks(tool, event.get("tool_input"), argv[0]):      # «спитати» від хука переважає «дозволяти» з налаштувань користувача
        sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": ROLE_ASKS if asks else ERRAND_ASKS}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

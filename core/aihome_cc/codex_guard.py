"""Запобіжник сесій агентів Mozok для Codex (AH-237): той самий, що в agent_guard.py, але мовою викликів Codex.

Codex подає хукам ті самі дані, що й Claude Code (назва інструмента, його вхід, тека), лише правка файлів у нього —
інструмент `apply_patch` з одним текстом латки на кілька файлів. Тут латка розкладається на перелік файлів, і кожен
проходить ті самі перевірки, що й Write / Edit: ключі Mozok закриті, перед правкою лягає копія для скасування ходу,
після — відбиток. На відміну від хука Claude Code, незрозумілий виклик тут не пропускається: латка, у якій не видно,
які файли вона змінить, або вхід, якого не розібрати, — відмова (код 2).

Codex кличе хук «після» й тоді, коли дію відхилено чи вона не вдалась. Відбиток «після» означає «це лишив агент», тож
він пишеться лише за відповіддю про успіх: інакше скасування ходу прибрало б те, що тим часом зробила людина.

Рядок, схожий на заголовок файла всередині вмісту латки, теж рахується за файл: зайва перевірка нікому не шкодить,
а пропущений файл обійшов би запобіжник.

Розмова з роллю (AH-301): інструмент, якого роль не має, — відмова, а про кожну команду «Майстра» хук сам питає людину й
чекає на відповідь. Codex питає не про все: «безпечні» команди й ті, що людина колись дозволила у власному Codex, він
виконує мовчки, — а хук кличе щоразу.

Запуск: python codex_guard.py <тека стану> [--undo <тека в base64> | --undo-after <тека в base64>] [--role <роль> [--plan] [--errand <тека в base64>] --ask <файл містка в base64>]
"""
from __future__ import annotations
import json
import os
import pathlib
import re
import sys

try:
    from . import agent_guard as guard, codex_roles
except ImportError:                      # Codex запускає файл напряму
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import agent_guard as guard          # type: ignore[no-redef]
    import codex_roles                   # type: ignore[no-redef]

PATCH_TOOL = "apply_patch"
WHERE = "Mozok: латку в команді оболонки не виконано: видно наперед лише «apply_patch <<'EOF' … EOF» без інших команд і з повними шляхами до файлів. Скористайтесь інструментом apply_patch."
_FULL = re.compile(r"^(?:[a-z]:)?[\\/](?:[^$%`~*?\[{]|(?<=\w)~(?=\d))*$", re.I)      # і без того, що оболонка розгорнула б по-своєму
# Єдина форма латки в оболонці, яку видно наперед: дослівний текст (лапки навколо мітки) і нічого до чи після нього.
_SHELL = re.compile(r"""^\s*apply_patch\s*<<\s*(['"])(\w+)\1[ \t]*\r?\n(?P<body>.*?)\r?\n\2\s*$""", re.S)
ROLE_PATCH = "Mozok: роль цієї розмови править файли лише інструментом apply_patch: тоді людина бачить зміни. Команду не виконано."
UNREAD = "Mozok: виклик інструмента не вдалося розібрати, його не виконано."
_SELF = guard._resolve(str(pathlib.Path(__file__).resolve()))
_FILE = re.compile(r"^\s*\*\*\*\s*(?:Add File|Update File|Delete File|Move to)\s*:\s*(.*?)\s*$", re.I)
_KNOWN = re.compile(r"^\*\*\*\s*(?:Begin Patch|End Patch|End of File|Environment ID\s*:.*)\s*$", re.I)
_DONE = re.compile(r"^Exit code: 0\s*$", re.M)
_TYPED = ("chars", "cmd", "script")      # текст, який виконає оболонка, під іншою назвою: ввід у запущену програму тощо
_BEGIN = re.compile(r"\*\*\*\s*Begin Patch", re.I)


def patch_paths(text) -> list[str] | None:
    """Файли, яких торкнеться латка (і звідки, і куди при перейменуванні). None — латку не розібрати."""
    if not isinstance(text, str) or not _BEGIN.search(text):
        return None
    out: list[str] = []
    for line in re.split(r"\r\n|\r|\n", text):
        m = _FILE.match(line)
        if m:
            path = m.group(1).strip().strip("\"'")
            if not path or "\x00" in path:
                return None
            out.append(path)
        elif line.startswith("***") and not _KNOWN.match(line):       # керівний рядок, якого ми не знаємо
            return None
    return list(dict.fromkeys(out)) or None


def _patch_of(tool: str, data) -> tuple[bool, list[str] | None]:
    """(чи це правка файлів, які саме). Латка буває й у команді оболонки: Codex виконує її так само, як apply_patch."""
    command = data.get("command") if isinstance(data, dict) else None
    if isinstance(command, list):
        command = "\n".join(str(c) for c in command)
    if tool == PATCH_TOOL:
        return True, patch_paths(command if isinstance(command, str) else data.get("input") if isinstance(data, dict) else None)
    for text in _texts(data):
        if _BEGIN.search(text):
            return True, patch_paths(text)
    return False, []


def _texts(data) -> list[str]:
    """Усе у вході, що може виконати оболонка, під якою б назвою воно не їхало."""
    rows = [data.get(k) for k in ("command", *_TYPED)] if isinstance(data, dict) else []
    return ["\n".join(map(str, r)) if isinstance(r, list) else r for r in rows if isinstance(r, (str, list)) and r]


def _shell_patch(data, paths: list[str]) -> bool:
    """Чи латка в оболонці має саме ту форму, з якої видно, що вона зробить."""
    texts = _texts(data)
    m = _SHELL.match(texts[0]) if len(texts) == 1 and isinstance(data.get("command"), str) else None
    return bool(m) and m["body"].strip().startswith("***") and not re.search(rf"^{m[2]}\s*$", m["body"], re.M) and all(_FULL.match(p) for p in paths)


def _own(path: str, cwd: str) -> bool:
    """Сам цей файл: змінений запобіжник нічого б не беріг."""
    return _SELF in (guard._resolve(path, guard._resolve(cwd)), guard._real(path, cwd))


def _applied(event: dict) -> bool:
    said = event.get("tool_response")
    return isinstance(said, str) and bool(_DONE.search(said[:400]))


def _views(data):
    """Вхід виклику так, як його перевіряє agent_guard: команда рядком і під звичною назвою."""
    if not isinstance(data, dict):
        return [data]
    command = data.get("command")
    out = [{**data, "command": " ".join(map(str, command))} if isinstance(command, list) else data]
    for key in _TYPED:
        v = data.get(key)
        if isinstance(v, (str, list)) and v:
            out.append({"command": v if isinstance(v, str) else " ".join(map(str, v))})
    return out


def _say(text: str) -> int:
    sys.stderr.buffer.write(text.encode("utf-8"))
    return 2


def _agreed(argv: list[str], event: dict, data) -> str | None:
    """Спитати людину про команду через ядро. Повертає, чому ні; None — дозволено. Не вдалося спитати — теж «ні»."""
    try:
        from .chat_perm import ask_core
    except ImportError:
        from chat_perm import ask_core   # type: ignore[no-redef]
    tid = event.get("tool_use_id")
    if not isinstance(data, dict) or not isinstance(tid, str) or not tid:
        return UNREAD
    env = json.loads(pathlib.Path(guard._b64_arg(argv, "--ask") or "").read_text(encoding="utf-8"))["mcpServers"]["mozok_ask"]["env"]
    if not isinstance(data.get("command"), str):
        return UNREAD
    os.environ.update({k: env[k] for k in ("MOZOK_CORE", "MOZOK_CHAT", "MOZOK_CHAT_KEY")})
    got = ask_core({"tool_name": "PowerShell" if os.name == "nt" else "Bash", "input": _views(data)[0], "tool_use_id": tid})
    return None if got.get("behavior") == "allow" else got.get("message") or UNREAD


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    after = guard._b64_arg(argv, "--undo-after")
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    except ValueError:
        event = None
    tool = event.get("tool_name") if isinstance(event, dict) else None
    if not isinstance(tool, str) or not tool:
        return 0 if after is not None else _say(UNREAD)
    role = (argv[argv.index("--role") + 1:] or ["?"])[0] or "?" if "--role" in argv else ""
    if role and after is None and (why := codex_roles.refusal(role, tool, "--plan" in argv)):
        return _say(why)
    if tool.startswith(guard.OWN_TOOLS):
        return 0
    data = event.get("tool_input")
    cwd = event.get("cwd") if isinstance(event.get("cwd"), str) else ""
    edits, paths = _patch_of(tool, data)
    if after is not None:                # правка вже відбулась: лише запис
        for path in (paths or []) if after and _applied(event) else []:
            guard.keep_after(after, "Edit", {"file_path": path}, cwd)
        return 0
    if edits and paths is None:
        return _say(UNREAD)
    # Латка в команді оболонки: у якій теці її буде виконано, хук не знає («cd …», workdir), тож шлях має бути повним.
    if role and edits and tool != PATCH_TOOL:
        return _say(ROLE_PATCH)
    if edits and tool != PATCH_TOOL and not _shell_patch(data, paths or []):
        return _say(WHERE)
    state = argv[0] if argv else ""
    if any(guard.blocked({"file_path": p}, state, cwd, "Edit") or _own(p, cwd) for p in paths or []):
        return _say(guard.REASON)
    root = guard._b64_arg(argv, "--errand")      # доручення править лише у своїй теці й не чіпає налаштувань (AH-345)
    for path in paths or [] if root is not None else []:
        if why := guard.errand_refusal("Edit", {"file_path": os.path.join(cwd or root, path)}, root):
            return _say(why)
    if role and not edits and any(guard._DOORS.search(text) for text in _texts(data)):      # ядро — лише інструментами mozok_*: там діють межі розмови
        return _say(guard.ERRAND_DOOR)
    if not edits:                        # латку вже перевірено за її шляхами; решта тексту в ній — вміст файлів
        look = guard.wild.Look(state, guard.ANY_FILES)
        where = [cwd, *(str(data[k]) for k in ("workdir", "cwd") if isinstance(data, dict) and isinstance(data.get(k), str) and data[k])]
        if any(guard.blocked(v, state, w if w == cwd else guard._folder(w, cwd), tool, look) for v in _views(data) for w in where):
            return _say(guard.REASON)
    if role and codex_roles.asks(role, tool):
        if isinstance(data, dict) and codex_roles.unmarkable(str(data.get("command"))):
            return _say(codex_roles.FIRST)
        if why := _agreed(argv, event, data):
            return _say(why)
        # Дозволено: далі Codex має спитати й сам, з текою та оболонкою (codex_roles.MARK).
        sys.stdout.buffer.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                                                   "updatedInput": {**data, "command": codex_roles.MARK + data["command"]}}}).encode("utf-8"))
    undo = guard._b64_arg(argv, "--undo")
    for path in (paths or []) if undo else []:
        guard.keep_before(undo, "Edit", {"file_path": path}, cwd)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:               # noqa: BLE001 — зламаний запобіжник не пропускає виклик, а відмовляє
        raise SystemExit(_say(f"{UNREAD} ({type(e).__name__})")) from None

"""Помічник ядра на боці агентів (AH-321): процес служби агентів, що виконує кілька відомих прохань про їхні файли.

    python -m aihome_cc.agent_place.helper      # рядок JSON {"do", ...} на вході — рядок {"ok"} чи {"error"} на виході
    python -m aihome_cc.agent_place.helper --once      # те саме для одного прохання, що може тривати: черги воно не тримає

Працює користувачем агентів, у його теці даних. Ядро знає всі шляхи саме (place.py) і вірить лише в «вдалось» чи «ні».
"""
from __future__ import annotations
import base64
import json
import os
import pathlib
import re
import shutil
import sys
import uuid

from .. import agent_guard, agent_roles, paths
from . import owner_asks

CHATS, FILES, KIT = paths.STATE / "agent_chats", paths.STATE / "agent_chat_files", paths.STATE / "agent_kit" / "mozok"
TERMINALS = paths.STATE / "agents"
UNDO = paths.STATE / agent_guard.UNDO_DIR
MAX_STATE = 256 * 1024
_guarded = False
_NAME = re.compile(r"[\w][\w .()-]{0,160}\Z")


def _name(value) -> str:
    if not isinstance(value, str) or not _NAME.match(value):
        raise ValueError("негодяща назва")
    return value


def _put(path: pathlib.Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(raw)
    tmp.chmod(0o600)
    tmp.replace(path)


def private(name: str, text: str) -> None:
    """Файл налаштувань розмови (сервери MCP з одноразовим ключем)."""
    _put(CHATS / _name(name), text.encode("utf-8"))


def token(text: str) -> None:
    """Токен, з яким агенти звертаються до ядра: лише агентський, прав власника він не дає."""
    _put(paths.STATE / "agent_token", text.encode("ascii"))


def guard(chat: str, errand_root: str = "", role: str = "") -> None:
    from ..agents import guard_settings
    if role and agent_roles.get(role) is None:
        raise ValueError("невідома роль")
    guard_works()
    guard_settings(CHATS, errand_root or None, undo_dir=str(UNDO / _name(chat)), chat=_name(chat), role=role)


def guard_works() -> None:
    """Без запобіжника сесія не стартує. Перевіряємо раз на життя помічника."""
    global _guarded
    if not _guarded:
        from ..agents import guard_selftest
        problem = guard_selftest()
        if problem:
            raise ValueError("запобіжник ключів не працює: " + problem)
        _guarded = True


def attach(chat: str, name: str, data: str) -> None:
    _put(FILES / _name(chat) / _name(name), base64.b64decode(data, validate=True))


def drop(chat: str) -> None:
    """Розмову закрито: її файлів у службі більше немає (сама сесія CLI лишається)."""
    chat = _name(chat)
    for p in CHATS.glob("*"):
        if chat in p.name:
            p.unlink(missing_ok=True)
    for root in (FILES, UNDO):
        shutil.rmtree(root / chat, ignore_errors=True)


def kit(files: dict) -> None:
    """Тека скілів Mozok рівно з цими файлами."""
    want = {}
    for rel, data in files.items():
        parts = pathlib.PurePosixPath(rel).parts
        if not parts or rel.startswith("/") or ".." in parts:
            raise ValueError("негодящий шлях")
        want[KIT.joinpath(*parts)] = base64.b64decode(data, validate=True)
    for p in list(KIT.rglob("*")) if KIT.is_dir() else []:
        if p.is_file() and p not in want:
            p.unlink(missing_ok=True)
    for p, raw in want.items():
        if not p.is_file() or p.read_bytes() != raw:
            _put(p, raw)


def folder(path: str) -> bool:
    return os.path.isdir(path)


def voice() -> bool:
    """Порожня тека розмов голосу (voice_ask.py)."""
    (paths.STATE / "voice_ask").mkdir(parents=True, exist_ok=True)
    return True


def inside(path: str, root: str) -> bool:
    return agent_guard.inside(path, root)


def refusal(tool: str, data: dict, root: str) -> str:
    return agent_guard.errand_refusal(tool, data, root) or ""


def programs() -> dict:
    from .. import agent_cli
    return {"claude": bool(agent_cli.claude_exe()), "codex": bool(agent_cli.codex_exe())}


# ---- термінали (terminals.py) ----
def terminal(tab: str, session: str) -> bool:
    """Перед запуском Claude Code в терміналі: його налаштування зі збирачем стану й запобіжником. Відповідь — чи така розмова вже є."""
    from ..agents import claude_session_args, renew_state, status_settings
    guard_works()
    renew_state(TERMINALS / f"{_name(tab)}.json")
    status_settings(_name(tab), directory=TERMINALS)
    return claude_session_args(str(uuid.UUID(session)), "")[1]


def terminal_states(tabs: list) -> dict:
    out = {}
    for key in ["_limits", *map(_name, tabs)]:
        try:
            path = TERMINALS / f"{key}.json"
            if path.stat().st_size <= MAX_STATE:
                out[key] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            pass
    return out


def terminal_drop(tab: str) -> bool:
    for suffix in (".json", ".settings.json", ".lock"):
        (TERMINALS / (_name(tab) + suffix)).unlink(missing_ok=True)
    drop(tab)
    return True


DO = {f.__name__: f for f in (private, token, guard, guard_works, attach, drop, kit, folder, voice, inside, refusal, programs, terminal, terminal_states, terminal_drop)} | owner_asks.QUICK


def answer(line: str, do: dict = DO) -> dict:
    n = None
    try:
        ask = json.loads(line)
        n = ask.pop("id", None)
        return {"id": n, "ok": do[ask.pop("do")](**ask)}
    except Exception as e:                    # noqa: BLE001 — помічник відповідає на все й не вмирає від одного прохання
        return {"id": n, "error": f"{type(e).__name__}: {e}"[:300]}


def main() -> None:
    owner_asks.umask = os.umask(0o077)
    paths.ensure()
    (pathlib.Path.home() / "work").mkdir(exist_ok=True)
    if sys.argv[1:] == ["--once"]:
        sys.stdout.buffer.write(json.dumps(answer(sys.stdin.readline(), owner_asks.ONCE), ensure_ascii=False).encode("utf-8", "replace"))
        return
    for line in sys.stdin:
        print(json.dumps(answer(line)), flush=True)      # лише ASCII: половина емоджі у файлі агента не має нас зупинити


if __name__ == "__main__":
    main()

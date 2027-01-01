"""Прохання власника про файли агентів (AH-329): виконує помічник (helper.py) на боці агентів, їхнім користувачем.

QUICK — миттєве, для довгого помічника. ONCE — те, що триває або щось змінює: лише окремим процесом, бо довгому помічникові ядро після
збою повторює прохання вдруге.

Ядро в ці теки не заглядає: пам'ять, сервери MCP, копії перед правками й назви файлів читає і змінює той самий код, що й у Windows,
тільки тут. Що з відповіді ядро бере, вирішують модулі на його боці: memory.py, mcp.py, undo.py, files.py.
"""
from __future__ import annotations
import logging
import os
import re

from .. import agent_guard, paths

UNDO = paths.STATE / agent_guard.UNDO_DIR
MEMORY = ("describe", "read", "save", "delete", "restore")
MCP = ("list", "quick", "add", "update", "remove", "logout")
TEXTS = 2 * 10 ** 6                  # знаків тексту на весь перелік пам'яті: довше читають по одному запису
NAMES = 4 * 10 ** 6                  # знаків у переліку файлів
umask: int | None = None             # з яким працюють самі агенти; помічник для своїх файлів бере суворіший


def _undo(chat: str):
    if not isinstance(chat, str) or not re.fullmatch(r"[\w-]{1,80}", chat):
        raise ValueError("негодяща назва")
    return UNDO / chat


def memory(act: str, cwds: list, args: list) -> dict:
    from ..agent_memory import AgentMemory, Changed, MemoryError_
    if act not in MEMORY:
        raise ValueError("невідома дія")
    try:
        got = getattr(AgentMemory(lambda: cwds), act)(*args)
    except Changed as e:
        return {"changed": str(e)}
    except MemoryError_ as e:
        return {"refused": str(e)}
    if act == "describe":
        left = TEXTS
        for item in got["items"]:
            item["text"] = item["text"][:left]
            left -= len(item["text"])
    return {"got": got}


def mcp(act: str, cwd: str, args: list) -> dict:
    """Сервери MCP для Claude Code: перелік, як для сторінки (без значень змінних і заголовків), або одна зміна цілком."""
    from ..mcp_servers import McpError
    from .mcp_careful import Careful
    if act not in MCP:
        raise ValueError("невідома дія")
    try:
        reg = Careful(logging.getLogger("mcp"), cwd=cwd)
        if act != "list":            # лише перелік ядро питає, не чекаючи кінця зміни: він застав би заміну посередині
            reg.recover()
        return {"got": getattr(reg, act)(*args) or {}}
    except McpError as e:
        return {"refused": str(e)}


def files(cwd: str) -> list:
    from .. import mentions
    out, left = [], NAMES
    for name in mentions.walk(cwd):
        left -= len(name)
        if left < 0:                 # краще коротший перелік, ніж жодного
            break
        out.append(name)
    return out


def spots(name: str, data: dict, cwd: str) -> dict:
    from .. import difftext
    got = difftext.spots(name, data, cwd)
    return {k: got[k] for k in ("exists", "at") if k in got}


def keep(chat: str, files: list, cwd: str) -> bool:
    """Копії перед правкою, яку власник щойно дозволив: поки картка чекала, файл могла змінити людина."""
    for path in files:
        agent_guard.keep_before(str(_undo(chat)), "Edit", {"file_path": path}, cwd)
    return True


def undo_plan(chat: str, since: float) -> list:
    from .. import turn_undo
    return _keys(turn_undo.plan(_undo(chat), since, str(paths.STATE)))


def _keys(rows: list[dict]) -> list[dict]:
    """Причини — ключами: слова до них ядро бере зі свого словника."""
    from ..turn_undo import WHY
    names = {text: key for key, text in WHY.items()}
    return [{**r, "why": names[r["why"]]} if "why" in r else r for r in rows]


def undo_apply(chat: str, since: float, confirm: str) -> dict:
    from .. import turn_undo
    if umask is not None:
        os.umask(umask)              # повернутий файл — файл агента, а не помічника
    try:
        done = turn_undo.apply(_undo(chat), since, str(paths.STATE), confirm=confirm, keep_root=UNDO / "undone", tag=chat[:8])
        return dict(done, skipped=_keys(done["skipped"]))
    except turn_undo.Drift:
        return {"drift": True}


QUICK = {f.__name__: f for f in (spots, keep)}
ONCE = {f.__name__: f for f in (memory, mcp, files, undo_plan, undo_apply)}

"""Де на цьому комп'ютері офіційні CLI агентів — Claude Code і Codex (AH-316: Windows і Linux).

Шукаємо в їхньому власному місці, у розширенні VS Code, далі — у PATH. Встановлює їх і входить у них людина.
"""
from __future__ import annotations
import glob
import os
import re
import shutil

WINDOWS = os.name == "nt"


def _home() -> str:
    return os.path.expandvars("%USERPROFILE%") if WINDOWS else os.path.expanduser("~")


def _extensions(name: str) -> list[str]:
    """Теки розширення VS Code; на сервері, куди заходять із VS Code через SSH, вони лежать у .vscode-server."""
    roots = [os.path.join(_home(), d, "extensions") for d in ((".vscode",) if WINDOWS else (".vscode", ".vscode-server"))]
    return [p for r in roots for p in glob.glob(os.path.join(glob.escape(r), name + "-*"))]


def _not_ours() -> bool:
    """Агенти живуть під власним користувачем (AH-321): їхні програми запускає лише їхня служба, ядро — ніколи."""
    return bool(os.environ.get("MOZOK_AGENT_SOCKET"))


def claude_exe() -> str | None:
    if _not_ours():
        return None
    exe = "claude.exe" if WINDOWS else "claude"
    p = os.path.join(_home(), ".local", "bin", exe)
    if os.path.exists(p):
        return p
    c = sorted(x for x in (os.path.join(d, "resources", "native-binary", exe) for d in _extensions("anthropic.claude-code")) if os.path.exists(x))
    return c[-1] if c else shutil.which("claude")


def _version_key(path: str) -> list[int]:
    """Числа з назви теки розширення: 1.10 новіше за 1.9."""
    return [int(n) for n in re.findall(r"\d+", os.path.basename(path))]


def _in_npm(found: str) -> list[str]:
    """Сам виконуваний файл Codex, якщо в PATH лежить обгортка npm."""
    if WINDOWS:
        return glob.glob(os.path.join(glob.escape(os.path.dirname(found)), "node_modules", "@openai", "**", "codex.exe"), recursive=True)
    package = os.path.dirname(os.path.dirname(os.path.realpath(found)))      # …/@openai/codex/bin/codex.js
    places = (os.path.join(glob.escape(package), "**", "codex"), os.path.join(glob.escape(os.path.dirname(package)), "codex-*", "**", "codex"))
    return [p for x in places for p in sorted(glob.glob(x, recursive=True)) if os.path.isfile(p) and os.access(p, os.X_OK)]


def codex_exe(wrapper: bool = False) -> str | None:
    """Офіційний CLI Codex: із PATH або з розширення VS Code. Розмові потрібен сам exe — обгортка npm (.cmd у Windows,
    сценарій node у Linux) запускає його окремим процесом, і зупинка обгортки лишила б справжній процес жити;
    wrapper=True — терміналові згодиться й вона."""
    if _not_ours():
        return None
    found = shutil.which("codex")
    script = bool(found) and (found if WINDOWS else os.path.realpath(found)).lower().endswith((".cmd", ".bat", ".ps1", ".js"))
    if found and not script:
        return found
    if found:
        inner = _in_npm(found)
        if inner or wrapper:
            return inner[0] if inner else found
    own = os.path.join(_home(), *(("AppData", "Local", "Programs", "OpenAI", "Codex", "bin", "codex.exe") if WINDOWS else (".local", "bin", "codex")))
    if os.path.exists(own):                  # щойно встановлений: у PATH ядра, яке вже працює, його ще немає
        return own
    for folder in sorted(_extensions("openai.chatgpt"), key=_version_key, reverse=True):
        exe = sorted(glob.glob(os.path.join(glob.escape(folder), "bin", *(("windows-*", "codex.exe") if WINDOWS else ("linux-*", "codex")))))
        if exe:
            return exe[0]
    return None

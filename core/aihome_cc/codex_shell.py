"""Рядок запуску оболонки в подіях Codex: «"C:\\…\\powershell.exe" -Command 'whoami'» → яка оболонка і що саме вона виконає.

`shell_of` — для показу: знімає обгортку, коли її видно, а сумнівне лишає як є. `exact` — для рішень (AH-301): розбирає
рядок на аргументи тими ж правилами лапок, якими Codex його склав, і відповідає лише тоді, коли це відома оболонка з
відомої теки й рівно одна команда. bash, sh і zsh для нього — одне й те саме «Bash», як і на картці."""
from __future__ import annotations
import os
import re

_SHELL = re.compile(r'^\s*(?:"([^"]+)"|(\S+))(?:\s+-(?:NoProfile|NoLogo|NonInteractive))*\s+-(?:Command|c|lc)\s+(.+)$', re.S | re.I)
_KNOWN_SHELL = re.compile(r"^(?:[a-z]:/windows/(?:system32|syswow64)/windowspowershell/v1\.0|[a-z]:/program files/powershell/\d+(?:-preview)?"
                          r"|[a-z]:/program files/git/(?:usr/)?bin|/bin|/usr/bin|/usr/local/bin|/opt/homebrew/bin)$", re.I)
_POWERSHELL, _POSIX = ("powershell.exe", "powershell", "pwsh.exe", "pwsh"), ("bash", "sh", "zsh", "bash.exe", "sh.exe")
DEFAULT = "PowerShell" if os.name == "nt" else "Bash"


def shell_of(command) -> tuple[str, str]:
    """(назва інструмента, сама команда) — без обгортки «powershell.exe -Command …», якщо її видно однозначно."""
    text = command if isinstance(command, str) else " ".join(map(str, command)) if isinstance(command, list) else ""
    m = _SHELL.match(text)
    full = re.sub(r"[\\/]+", "/", m.group(1) or m.group(2)) if m else ""      # Codex подвоює «\\» у шляху
    exe, folder = os.path.basename(full).lower(), os.path.dirname(full)
    if folder and not _KNOWN_SHELL.match(folder):       # «powershell.exe» із чужої теки — не оболонка, а невідома програма: показуємо як є
        m = None
    name = "PowerShell" if exe in _POWERSHELL else "Bash"
    if not m or not (name == "PowerShell" or exe in _POSIX):
        return DEFAULT, text
    inner = m.group(3).strip()
    if len(inner) > 1 and inner[0] == inner[-1] and inner[0] in "\"'" and inner[0] not in inner[1:-1]:
        inner = inner[1:-1]
    return name, inner


def split(line: str) -> list[str] | None:
    """Рядок на аргументи за правилами лапок POSIX. None — лапку не закрито."""
    out, cur, quote, k = [], None, "", 0
    while k < len(line):
        c = line[k]
        if quote == "'":
            quote, cur = ("", cur) if c == "'" else (quote, cur + c)
        elif c == "\\" and k + 1 < len(line) and (not quote or line[k + 1] in '$`"\\'):
            k += 1
            cur = (cur or "") + line[k]
        elif quote:
            quote, cur = ("", cur) if c == '"' else (quote, cur + c)
        elif c in "\"'":
            quote, cur = c, cur or ""
        elif c in " \t\r\n":
            if cur is not None:
                out.append(cur)
            cur = None
        else:
            cur = (cur or "") + c
        k += 1
    if quote:
        return None
    return out if cur is None else [*out, cur]


def exact(command) -> tuple[str, str] | None:
    """(назва інструмента, команда дослівно), якщо це відома оболонка за повним шляхом і рівно одна команда. None — не видно."""
    args = list(command) if isinstance(command, list) else split(command) if isinstance(command, str) else None
    if not args or not all(isinstance(a, str) for a in args) or len(args) < 3:
        return None
    full = re.sub(r"[\\/]+", "/", args[0])
    exe, folder, flags = os.path.basename(full).lower(), os.path.dirname(full), [a.lower() for a in args[1:-1]]
    if not _KNOWN_SHELL.match(folder):
        return None
    if exe in _POWERSHELL:
        return ("PowerShell", args[-1]) if flags[-1] == "-command" and set(flags[:-1]) <= {"-noprofile", "-nologo", "-noninteractive"} else None
    return ("Bash", args[-1]) if exe in _POSIX and flags in (["-c"], ["-lc"]) else None

"""Що з визначення сервера MCP можна показати (AH-165, AH-346): адреси, аргументи й рядок запуску без значень секретів.

Усіх способів записати ключ не перелічити: ключ у самому шляху адреси чи в аргументі без назви лишається видним. Надійно сховане лише
те, що лежить у змінних середовища й заголовках сервера: їхніх значень вікно не бачить ніколи."""
from __future__ import annotations
import re

_SECRETISH = re.compile(r"(?i)(token|secret|password|passwd|api[-_]?key|apikey|auth|bearer|credential|cookie)|(^|[-_.])(key|pat|pwd|pass|passphrase|signature)$")
_TOKEN = re.compile(r"(?i)\b(gh[pousr]_|github_pat_|sk-|xox[a-z]-|glpat-|eyJ[\w-]{8}|AKIA[A-Z0-9]{8}|bearer\s|basic\s)")      # значення, яке саме каже, що воно ключ
_ENV, _HEADER, _USER = ("-e", "--env"), ("-H", "--header", "--headers"), ("-u", "--user")
_FLAG = re.compile(r"^-{1,2}[A-Za-z][\w.-]*(=|$)")
_NEXT = re.compile(r"^(-[A-Za-z]|--[a-z][a-z-]*(=.*)?)$", re.S)      # прапорець, а не ключ, що випадково почався з «-»
# Ціла команда чи рядок з'єднання одним аргументом: «… --token x», «set API_KEY=x && …», «Password=x;»
_INSIDE = re.compile(r"(?i)(?:token|secret|passw\w*|pwd|api[-_]?key|apikey|auth\w*|credential\w*|[-_]key|[-_]pat)[\"']?(?:\s*[=:]\s*|\s+)[^\s;&]")


def safe_url(url: str) -> str:
    """URL для показу: значення параметрів і дані входу в адресі приховано."""
    url = re.sub(r"//[^/@\s:]*:(?!\d+(?:/|$))\S*@", "//***@", str(url))      # пароль міг мати «/» чи «@»
    url = re.sub(r"//[^/@\s]+@", "//***@", url)
    return re.sub(r"([?&#][^=&\s]+)=[^&\s]*", r"\1=***", url)


def _pair(a: str) -> str:
    """Значення після -e чи --header: назва лишається, саме значення — ні, хоч би як його назвали."""
    m = re.match(r"^([\w.-]+)(=|:\s*)(.+)$", a, re.S)
    return m[1] + m[2] + "***" if m else _one(a)


def _one(a: str) -> str:
    m = re.match(r"^(-{0,2}[\w.-]+)=(.*)$", a, re.S)
    if m:
        return m[1] + "=" + ("***" if _SECRETISH.search(m[1]) else _pair(m[2]) if m[1] in _ENV + _HEADER else _one(m[2]))
    m = re.match(r"^([\w.-]+)(:\s*)(?!//)(.+)$", a, re.S)
    if m and _SECRETISH.search(m[1]):
        return m[1] + m[2] + "***"
    if _TOKEN.search(a) or a.lstrip()[:1] in ("{", "[") and re.search(r"(?i)token|secret|passw|key|auth|credential", a):
        return "***"
    if re.search(r"[\s;]", a) and _INSIDE.search(a):
        return "***"
    return safe_url(a) if "://" in a else a


def safe_args(args: list[str]) -> list[str]:
    """Аргументи для показу. Приховано: усе після прапорця на кшталт --token, значення в «ключ=значення» і «Заголовок: значення», усе після
    -e / --env / --header, дані входу й параметри в адресах, а також значення, схожі на ключ."""
    out, before = [], ""
    for a in map(str, args):
        flag = bool(_FLAG.match(a))
        if before and not _NEXT.match(a):
            out.append(_pair(a) if before in _ENV + _HEADER + _USER else a if before == "-p" and re.match(r"^[\d.:]+(/\w+)?$", a) else "***")
            before = ""
            continue
        before = a if flag and "=" not in a and (a in (*_ENV, *_HEADER, *_USER, "-p") or _SECRETISH.search(a)) else ""
        out.append(_one(a))
    return out


def safe_target(target: str) -> str:
    """Рядок запуску, який CLI склеїв сам: де межі аргументів, уже не видно, тож після першого заголовка решту не показуємо."""
    words, out = re.findall(r"""(?:[^\s"']|"[^"]*"|'[^']*')+|\S+""", str(target)), []
    for i, w in enumerate(words):
        bare = w.strip("\"'")
        flag, _, name = bare.rpartition("=")
        name = name.strip("\"'{[,")
        if name.endswith(":") and (_SECRETISH.search(name[:-1].strip("\"'")) or flag in _HEADER or i and words[i - 1] in _HEADER) or bare.lower() in ("bearer", "basic"):
            return " ".join([*safe_args(out), w, "***"])
        out.append(bare)
    return " ".join(safe_args(out))

"""Що з визначення сервера MCP можна показати (AH-165, AH-346): адреси, аргументи й рядок запуску без значень секретів."""
from __future__ import annotations
import re

_SECRETISH = re.compile(r"(?i)(token|secret|password|passwd|api[-_]?key|apikey|auth|bearer|credential|cookie)|(^|[-_.])(key|pat|pwd|pass|passphrase|signature)$")
_TOKEN = re.compile(r"(?i)\b(gh[pousr]_|github_pat_|sk-|xox[a-z]-|glpat-|eyJ[\w-]{8}|AKIA[A-Z0-9]{8}|bearer\s|basic\s)")      # значення, яке саме каже, що воно ключ
_ENV, _HEADER = ("-e", "--env"), ("-H", "--header", "--headers")
_FLAG = re.compile(r"^-{1,2}[A-Za-z][\w.-]*(=|$)")


def safe_url(url: str) -> str:
    """URL для показу: значення параметрів і дані входу в адресі приховано."""
    url = re.sub(r"//[^/@\s]+@", "//***@", str(url))
    return re.sub(r"([?&][^=&\s]+)=[^&\s]*", r"\1=***", url)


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
    return safe_url(a) if "://" in a else a


def safe_args(args: list[str]) -> list[str]:
    """Аргументи для показу. Приховано: усе після прапорця на кшталт --token, значення в «ключ=значення» і «Заголовок: значення», усе після
    -e / --env / --header, дані входу й параметри в адресах, а також значення, схожі на ключ."""
    out, before = [], ""
    for a in map(str, args):
        flag = bool(_FLAG.match(a))
        if before and not flag:
            out.append("***" if before not in _ENV + _HEADER else _pair(a))
            before = ""
            continue
        before = a if flag and "=" not in a and (a in _ENV + _HEADER or _SECRETISH.search(a)) else ""
        out.append(_one(a))
    return out


def safe_target(target: str) -> str:
    """Рядок запуску, який CLI склеїв сам: де межі аргументів, уже не видно, тож після першого заголовка решту не показуємо."""
    words, out = str(target).split(), []
    for i, w in enumerate(words):
        bare = w.strip("\"'")
        flag, _, name = bare.rpartition("=")
        name = name.strip("\"'{[,")
        if name.endswith(":") and (_SECRETISH.search(name[:-1].strip("\"'")) or flag in _HEADER or i and words[i - 1] in _HEADER) or bare.lower() in ("bearer", "basic"):
            return " ".join([*safe_args(out), w, "***"])
        out.append(bare)
    return " ".join(safe_args(out))

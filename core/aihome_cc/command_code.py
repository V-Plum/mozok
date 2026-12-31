"""Які слова команди завдання — код, а які — дані (AH-321, Linux).

Ядро перевіряє, чи не може хтось інший змінити код, який воно запускає (`os_trust`). Дані (куди писати копію, який журнал
читати) бувають чужими, і відмовляти через них не можна; пропущений сценарій — діра. Тому сценарій інтерпретатора
впізнаємо за місцем у команді, а не лише за назвою. Код усередині рядка (`bash -c "…"`) не розбираємо: його написав
власник завдання, і за шляхи в ньому відповідає він.
"""
from __future__ import annotations
import errno
import os
import re
import stat

CODE = (".py", ".pyz", ".sh", ".js", ".mjs", ".cjs", ".ts", ".pl", ".rb", ".php", ".ps1", ".psm1")
# інтерпретатор: параметри, за якими йде ще слово; параметри, після яких код — у самому рядку або модуль за назвою
KINDS = [(re.compile(name), frozenset(takes.split()), re.compile(inline)) for name, takes, inline in (
    (r"(ba|da|z|k)?sh", "-O +O -o +o --rcfile --init-file", r"-[a-zA-Z]*c[a-zA-Z]*"),
    (r"python[\d.]*", "-X -W --check-hash-based-pycs", r"-[a-zA-Z]*[cm]"),
    (r"node|bun|deno", "-r --require --import --loader --experimental-loader --preload -C --conditions --config", r"-e|-p|-pe|--eval|--print"),
    (r"perl|ruby", "-I -r", r"-(?![MmIr])[a-zA-Z]*[eE]"),
    (r"php", "-c -d", r"-r"),
    (r"pwsh", "-ExecutionPolicy -ep -WorkingDirectory -wd", r"(?i:-command|-c|-encodedcommand|-e|-ec)"),
)]
AROUND = {"env": 0, "nice": 0, "ionice": 0, "timeout": 0, "nohup": 0, "setsid": 0, "stdbuf": 0, "taskset": 0, "chrt": 0, "time": 0, "sudo": 0,
          "flock": 1}                         # запускають іншу програму; число — скільки шляхів перед нею ще не код (файл замка)
NUMBER = re.compile(r"0x[\da-f]+|[\d.,:-]+[smhd]?")
FLAG = re.compile(r"-[inEHvxe]|-[a-z][\dA-Z].*|--[\w-]+=.*|--(foreground|preserve-status|nonblock|ignore-environment|non-interactive|wait|fork)|--")     # значення не беруть
OF_AROUND = ("-C", "--chdir", "-o", "--output", "-u", "-g")     # їхні параметри, за якими йде не програма


def _kind(word: str):
    name = os.path.basename(word)
    return next((k for k in KINDS if k[0].fullmatch(name)), None)


def named(words: list[str]) -> tuple[set[int], set[int]]:
    """Номери слів, що є кодом, хоч би як звались, і номери слів, що є текстом програми, а не шляхом.

    Слово без «/» і без знайомого закінчення сценарієм не вважаємо й шукаємо далі: `-euo pipefail /srv/job`. Помилитись
    краще в бік перевірки: зайве слово скаже власникові про права, пропущене — віддасть ядро."""
    code, text = set(), set()
    kind, k, skip = (_kind(words[0]), 1, AROUND.get(os.path.basename(words[0]), -1)) if words else (None, 0, -1)
    while kind is None and skip >= 0 and k < len(words):      # env NAME=… python3 …: шукаємо, що він запускає
        w, name = words[k], os.path.basename(words[k])
        k += 1
        if w.startswith("-") or "=" in w or words[k - 2] in OF_AROUND:
            continue
        if name in AROUND:
            code.add(k - 1)
            skip = AROUND[name]
        elif NUMBER.fullmatch(w):             # nice -n 5, timeout 30s, taskset 0x3
            continue
        elif skip > 0:
            skip -= 1
        elif "/" in w or _kind(w):
            code.add(k - 1)
            kind = _kind(w)
            if kind is None:                  # програма не інтерпретатор: далі — її дані
                break
        elif not words[k - 2].startswith("-") or FLAG.fullmatch(words[k - 2]):      # nice cp /a /b; після незнайомого параметра — може, його значення
            break
    if kind is None:
        return code, text
    _, takes, inline = kind
    while k < len(words):
        w = words[k]
        if w in takes:                        # node -r /srv/x: і це код, а сценарій ще попереду
            code.add(k + 1)
            k += 1
        elif w.split("=")[0] in takes:        # --require=/srv/x
            code.add(k)
        elif inline.fullmatch(w):
            text.add(k + 1)
            break
        elif not w.startswith(("-", "+")) and ("/" in w or w.endswith(CODE)):
            code.add(k)
            break
        k += 1
    return code, text


def _is_script(path: str) -> bool:
    if path.endswith(CODE):                   # навіть якщо файла ще немає або його не видно: хто його там створить?
        return True
    try:
        st = os.stat(path)
    except OSError as e:                      # є, але не видно, що там: нехай скаже перевірка
        return e.errno not in (errno.ENOENT, errno.ENOTDIR, errno.ENAMETOOLONG, errno.EINVAL)
    return stat.S_ISREG(st.st_mode) and bool(st.st_mode & 0o111)


def programs(defs: list[dict]) -> list[str]:
    """Що перевірити для завдань: самі програми, а для сценаріїв і робочих тек — теки цілком (сусідні модулі теж код)."""
    out = []
    for d in defs:
        for part in (d, d.get("native") if isinstance(d.get("native"), dict) else {}):
            cmd = part.get("command")
            words = [w for w in (cmd if isinstance(cmd, list) else [cmd]) if isinstance(w, str)]
            cwd = part.get("cwd") if isinstance(part.get("cwd"), str) and part["cwd"].startswith("/") else ""
            if cwd.strip("/"):
                out.append(cwd)
            code, text = named(words)
            for k, w in enumerate(words):
                if k in text:
                    continue
                if w.startswith("--") and "=/" in w:          # --require=/srv/x
                    w = w.split("=", 1)[1]
                full = w if w.startswith("/") else os.path.join(cwd, w) if cwd and "/" in w else ""
                if full and k == 0:
                    out.append(full)
                elif full and (k in code or _is_script(full)):
                    out.append(os.path.dirname(full) if os.path.dirname(full) != "/" else full)
    return list(dict.fromkeys(out))

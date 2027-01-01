"""Чи є в запиті агента секрет — перш ніж він піде до Telegram (AH-305).

chat_text.mask шукає секрети в розповіді людини, де назва й значення стоять поруч. Тут — дані виклику, тож дивимось по одному
полю: сам текст поля; поле, назване паролем чи ключем; пару «назва — значення»; перелік аргументів; файл, де тримають паролі.
Хибна тривога теж шкодить: із телефона вже не дозволити звичайного запиту. Тому посилання на секрет ($TOKEN, get_token()) —
не секрет, а номери задач і лічильники токенів — не ключі. Усього це не впіймає: налаштування так і кажуть — «схоже».
"""
from __future__ import annotations
import json
import re

from . import chat_text

MAX_RAW, MAX_BUILT = 12_000, 40_000       # знаків: повідомлення вміщає 3500, а складні правила на довгому тексті повільні
_NAMED = re.compile(r"(?i)passw(?:or)?d|passphrase|passcode|(?<![a-z])(?:pass|pwd|psk|pin|pin[_\-]?code)(?![a-z])|secret|token|credential|authorization|cookie|"
                    r"(?:api|private|access|secret|encryption|signing|auth|network)[_\-. ]?key|парол|токен|секрет")
_PLAIN = re.compile(r"(?i)(?:page|next|sync|continuation|cancel\w*)[_\-]?token$|tokeni[sz]|(?:policy|length|count|limit|type|enabled|required|expires?(?:_?(?:in|at))?|_?id|url|path|file|name)$")
_TOKENS = re.compile(r"(?i)tokens?(?:_\w+)?$|_tokens?$")
_REF = re.compile(r"\$\{[^}\n]*\}|\$env:\w+|\$[A-Za-z_]\w*|%[A-Za-z_]\w*%|\{\{[^}\n]*\}\}|<[^<>\n\d]{1,60}>")
_CALL = re.compile(r"\$\(|\b[A-Za-z_][\w.]*\(")
_BLOCK = re.compile(r"(?m)^([ \t]*(?:async |}? ?)?(?:if|elif|else|while|for|def|class|with|except|case)\b[^\n]*):[ \t]*$")
_WORDS = re.compile(r"(?i)([:=][ \t]*)([\"'])(?:passwords?|parole?|парол[ьі]|tokens?|токени?|secrets?|секрети?|passphrase|pin|пін)\2")
_CARRY = re.compile(r"(?i)[\"']•••[^\"'\n]{0,3}[\"']|\b(?:bearer|basic|token)[ \t]+•••")
_COMMANDS = re.compile(r"(?i)\b(?:echo|printf)\b(?=[^\n|]*?[^\s|•\x22\x27])[^\n|]*\|[ \t]*sudo\b[^\n|;&]*[ \t]-\w*(?-i:S)|\bredis-cli\b[^\n|;&]*[ \t]-a[ \t]+(?!•••)\S|"
                       r"\bopenssl\b[^\n|;&]*[ \t](?:-k[ \t]+(?!•••)\S|-pass(?:in|out)?[ \t]+pass:(?!•••)\S)|\bConvertTo-SecureString\b[^\n|;&]*?[\"'](?!•••)[^\"'\n]+[\"']")
_INTO = re.compile(r"(?i)(?:(?<![\d&=\-])>>?|\btee\b|\b(?:set|add)-content\b|\bout-file\b)(?:[ \t]+-\w+)*[ \t]*[\"']?([^\s\"'|;&<>]+)")
_FILE = re.compile(r"(?i)(?:^|[\\/])(?:(?:[^\\/]*[._\-])?(?:secrets?|credentials?|passwords?|passwd|tokens?)(?:[._\-][^\\/]*)?\.(?:ya?ml|json|txt|ini|cfg|conf|toml|csv|xml|properties|env|local)|"
                   r"(?:[^\\/.]*[_\-])?(?:secrets?|credentials?|passwd|token)|\.env(?!\.(?:example|sample|template|dist)$)(?:\.[^\\/]*)?|[^\\/]+\.(?:env|pem|key|p12|pfx|p8|pass|ppk|kdbx|jks)|"
                   r"id_(?:rsa|dsa|ecdsa|ed25519)|\.(?:netrc|pgpass|npmrc|pypirc|htpasswd|git-credentials))$")
_WHAT, _VALUE = ("name", "key", "field", "label", "variable", "param", "header", "title"), ("value", "val", "text", "content", "data", "default", "values")
_WHERE, _BODY = ("file_path", "notebook_path", "path", "file", "filename", "move_to", "dest", "destination", "target"), ("content", "contents", "text", "data", "body", "new_string", "new_source", "edits", "patch")


class TooBig(Exception):
    """Даних більше, ніж тут варто перевіряти."""


def leaves(value) -> list[tuple[str, str]]:
    """Усі поля виклику по одному: (назва, значення). Вкладене — з повним шляхом, порожнє теж видно."""
    if len(json.dumps(value, ensure_ascii=False, default=str)) > MAX_RAW:
        raise TooBig
    out, size = [], 0
    def walk(v, key):
        nonlocal size
        if isinstance(v, dict) and v:
            for k, x in v.items():
                walk(x, f"{key}.{k}" if key else str(k))
        elif isinstance(v, (list, tuple)) and v:
            for i, x in enumerate(v, 1):
                walk(x, f"{key}[{i}]")
        else:
            text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
            size += len(key) + len(text)
            if size > MAX_BUILT:                  # довга назва повторюється на кожному елементі переліку
                raise TooBig
            out.append((key, text))
    walk(value, "")
    return out


def _names(name) -> bool:
    return isinstance(name, str) and len(name) <= 200 and bool(_NAMED.search(name)) and not _PLAIN.search(name.strip())


def _filled(name: str, v) -> bool:
    """Чи є в полі з такою назвою саме значення, а не порожнеча, посилання чи лічильник."""
    if v is None or isinstance(v, bool) or isinstance(v, (int, float)) and _TOKENS.search(name):
        return False
    text = _REF.sub("", str(v)).strip()
    return bool(text) and not re.fullmatch(r"(?i)[*•.\-_x]+|(?:bearer|basic)|true|false|none|null|[a-z_][\w.]*\(\)", text)


def _calm(text: str) -> str:
    """Те, що лише посилається на секрет, — позначкою, яку маскування обминає; вміст дужок лишається на перевірку."""
    text = _CALL.sub("••• (", _REF.sub("•••", _WORDS.sub(r"\1•••", _BLOCK.sub(r"\1", text))))
    return _CARRY.sub("•••", _CARRY.sub("•••", text))


def _told(text: str, known) -> bool:
    """Чи видно секрет у самому тексті."""
    if any(isinstance(k, str) and len(k) >= 6 and k in text for k in known):
        return True
    text = _calm(text)
    return bool(_COMMANDS.search(text)) or chat_text.mask(text) != text


def _pairs(value, under: bool = False) -> bool:
    """Поле, назване паролем (і все в ньому), або пара «назва — значення» в сусідніх полях."""
    if isinstance(value, dict):
        what = next((n for k in _WHAT if (n := value[k].get("name") if isinstance(value.get(k), dict) else value.get(k)) and _names(n)), None)
        for k, v in value.items():
            named = under or _names(str(k)) or what is not None and k in _VALUE
            if _pairs(v, named) if isinstance(v, (dict, list, tuple)) else named and _filled(str(k), v):
                return True
        return False
    return any(_pairs(v, under) if isinstance(v, (dict, list, tuple)) else under and _filled("", v) for v in value) if isinstance(value, (list, tuple)) else False


def _rows(value):
    """Переліки простих значень — одним рядком: ["--password", "…"]."""
    if isinstance(value, (list, tuple)) and len(value) > 1 and all(isinstance(v, (str, int, float)) for v in value):
        yield " ".join(str(v) for v in value)
    for v in value.values() if isinstance(value, dict) else value if isinstance(value, (list, tuple)) else ():
        yield from _rows(v)


def holds_secret(data, known=(), *texts: str) -> bool:
    fields = leaves(data)
    if sum(map(len, texts)) > MAX_BUILT:
        raise TooBig
    if _pairs(data) or secret_file(data):
        return True
    keys = "\n".join(dict.fromkeys(k for k, _v in fields if len(k) > 20))      # назвою поля може бути що завгодно
    return any(_told(x, known) for x in dict.fromkeys((*texts, keys, *(v for _k, v in fields), *_rows(data))) if x)


def secret_file(data) -> bool:
    """Запис у файл, де тримають паролі й ключі: саме значення без назви поруч нічим себе не видає."""
    if any(_FILE.search(str(x)) for x in getattr(data, "paths", ())):
        return True
    if not isinstance(data, dict):
        return False
    if any(k in data for k in _BODY) and any(isinstance(data.get(k), str) and _FILE.search(data[k].strip()) for k in _WHERE):
        return True
    return isinstance(data.get("command"), str) and any(_FILE.search(m) for m in _INTO.findall(data["command"]))

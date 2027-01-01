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
_NAMED = re.compile(r"(?i)passw(?:or)?d|passphrase|passcode|(?<![a-z])(?:pass|pwd|psk|pin|pin[_\-]?code)(?![a-z])|secret(?!ar)|token|credential|authorization|cookie|"
                    r"(?:api|private|access|secret|encryption|signing|auth|network)[_\-. ]?key|парол|токен|секрет")
_PLAIN = re.compile(r"(?i)(?:page|next|sync|continuation|cancel\w*)[_\-]?token$|tokeni[sz]|(?:policy|length|count|limit|type|enabled|required|expires?(?:_?(?:in|at))?|_?id|url|path|file|name|label|placeholder|hint|title|message|error|colou?r|consent)$")
_TOKENS = re.compile(r"(?i)tokens?(?:_\w+)?$|_tokens?$")
_REF = re.compile(r"\$\{[^}\n]*\}|\$env:\w+|(?<!')\$[A-Za-z_]\w*|%[A-Za-z_]\w*%|\{\{[^}\n]*\}\}|<(?!/)[^<>\n\d]{1,60}>(?![^<\n]*</)")      # '$…' в одинарних лапках і <тег>…</тег> — не посилання
# Порівняння й назви на кшталт «passwordLabel» — не значення ніде.
_ALWAYS = [(re.compile(r":="), "="),
           (re.compile(r"[!=]==?[ \t]*(?:undefined|null|nil|None|true|false|True|False|[\"']{2})"), " "),
           (re.compile(r"(?i)[\w\-]{0,60}(?:password|passwd|token|secret|key)[\w\-]{0,20}?(?:label|placeholder|hint|title|message|error|colou?r)(?![\w])"), "x")]
# У файлі з кодом слово без лапок — назва, а не сам пароль: «self.token = token», «apiKey: process.env.API_KEY», «conf["token"]».
# У команді, YAML чи .env те саме слово без лапок і є паролем, тож там цих правил немає.
_CODE = [(re.compile(r"([:=][ \t]*)(?:await|new|yield)[ \t]+"), r"\1"),
         (re.compile(r"([:=][ \t]*)[A-Za-z_][\w.]{0,80}\[[ \t]*[\"'][^\"'\n]{0,80}[\"'][ \t]*\]"), r"\1•••"),
         (re.compile(r"([:=][ \t]*)(?![A-Za-z_.]*\d)[A-Za-z_]+(?:\??\.[A-Za-z_]+)+(?=[,;)\s]|$)"), r"\1•••"),
         (re.compile(r"(:[ \t]*)[A-Z][A-Za-z]{1,20}\[[^\]\n\d]{1,80}\]"), r"\1•••"),
         (re.compile(r"(?i)([:=][ \t]*)[a-z_]{0,40}(?:password|passwd|token|secret|key|credentials?)(?=[,;)\s]|$)"), r"\1•••")]
# Розповідь: «Токен: брати зі сховища». Лише в планах, текстах .md і повідомленнях у коді.
_PROSE = [(re.compile(r"(?i)([:=][ \t]*)(?:must|should|cannot|can|is|are|not|required|invalid|missing|too|stored|read|taken|from|in|зберіга\w+|брати|беремо|береться|лежить|має|не|у|в|із|зі|з|через|від|лише)(?=[ \t]+[^\W\d])"), r"\1•••")]
_CODE_FILE = re.compile(r"(?i)\.(?:py|pyi|[cm]?[jt]sx?|svelte|vue|go|rs|java|kt|kts|cs|c|cc|cpp|h|hpp|swift|rb|php|lua|dart|css|scss|gd)$")
_CALL = re.compile(r"\$\(|\b[A-Za-z_][\w.]*\(")
_BLOCK = re.compile(r"(?m)^([ \t]*(?:async |}? ?)?(?:if|elif|else|while|for|def|class|with|except|case)\b[^\n]*):[ \t]*$")
_WORDS = re.compile(r"(?i)([:=][ \t]*)([\"'])(?:passwords?|parole?|парол[ьі]|tokens?|токени?|secrets?|секрети?|passphrase|pin|пін)\2")
_CARRY = re.compile(r"(?i)[\"'`]•••[^\"'`\n]{0,3}[\"'`]|\b(?:bearer|basic|token)[ \t]+•••")
_COMMANDS = re.compile(r"(?i)\b(?:echo|printf)\b(?=[^\n|]*?[^\s|•\x22\x27])[^\n|]*\|[ \t]*sudo\b[^\n|;&]*[ \t]-\w*(?-i:S)|\bredis-cli\b[^\n|;&]*[ \t]-a[ \t]+(?!•••)\S|"
                       r"\bopenssl\b[^\n|;&]*[ \t](?:-k[ \t]+(?!•••)\S|-pass(?:in|out)?[ \t]+pass:(?!•••)\S)|\bmosquitto_(?:pub|sub|rr)\b[^\n|;&]*[ \t](?-i:-P)[ \t]+(?!•••)\S|\bdocker[ \t]+login\b[^\n|;&]*[ \t](?-i:-p)[ \t]+(?!•••)\S|\bschtasks\b[^\n|;&]*[ \t]/rp[ \t]+(?!•••)\S|\bzip\b[^\n|;&]*[ \t](?-i:-P)[ \t]+(?!•••)\S|"
                       r"\bnet[ \t]+user[ \t]+[^\s/]+[ \t]+(?!•••)[^\s/*]|\bConvertTo-SecureString\b[^\n|;&]*?[\"'](?!•••)[^\"'\n]+[\"']")
_SETS = re.compile(r"(?i)\b(?:set_?password|set_?token|set_?secret|username_pw_set)\([ \t]*(?:[\"'][^\"'\n]*[\"'][ \t]*,[ \t]*)?[\"'](?!•••)[^\"'\n]+[\"']")
_INTO = re.compile(r"(?i)(?:(?<![\d&=\-])>>?|\btee\b|\b(?:set|add)-content\b|\bout-file\b)(?:[ \t]+-\w+)*[ \t]*[\"']?([^\s\"'|;&<>]+)")
_FILE = re.compile(r"(?i)(?:^|[\\/])(?:(?:[^\\/]*[._\-])?(?:secrets?|credentials?|passwords?|passwd|tokens?)(?:[._\-][^\\/]*)?\.(?:ya?ml|json|txt|ini|cfg|conf|toml|csv|xml|properties|env|local)|"
                   r"(?:[^\\/.]*[_\-])?(?:secrets?|credentials?|passwd|token)|\.env(?!\.(?:example|sample|template|dist)$)(?:\.[^\\/]*)?|[^\\/]+\.(?:env|pem|key|p12|pfx|p8|pass|ppk|kdbx|jks)|"
                   r"id_(?:rsa|dsa|ecdsa|ed25519)[^\\/.]*|\.(?:netrc|pgpass|npmrc|pypirc|htpasswd|git-credentials))(?:\.(?:bak|old|orig|backup|save|\d+)|~)?$")
# Де стоїть назва — і де шукати значення: у «name» буває й просто заголовок, тож «text» поруч із ним ще не пароль.
_WHAT = ("name", "key", "variable", "param", "header", "field", "label", "element", "selector", "setting", "option", "property", "item", "path")
LABELS = frozenset(_WHAT)
_VALUE, _TYPED = ("value", "val", "default", "values", "new"), ("text", "content", "data")
_WHERE, _BODY = ("file_path", "notebook_path", "path", "uri", "file", "filename", "move_to", "dest", "destination", "target"), ("content", "contents", "text", "data", "body", "new_string", "new_source", "edits", "patch")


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
    return bool(text) and not re.fullmatch(r"(?i)[*•.\-_x]+|(?:bearer|basic)|true|false|yes|no|on|off|так|ні|none|null|[a-z_][\w.]*\(\)", text)


def _kind(data) -> list:
    """Які послаблення доречні: правка файла з кодом, розповідь чи жодних."""
    files = [str(x) for x in getattr(data, "paths", ())] or [data[k] for k in ("file_path", "notebook_path", "path") if isinstance(data, dict) and isinstance(data.get(k), str)]
    if files:
        return [*_CODE, *_PROSE] if all(_CODE_FILE.search(x) for x in files) else _PROSE if all(x.lower().endswith(".md") for x in files) else []
    return _PROSE if isinstance(data, dict) and isinstance(data.get("plan"), str) else []


def _calm(text: str, more=()) -> str:
    """Те, що лише посилається на секрет, — позначкою, яку маскування обминає; вміст дужок лишається на перевірку."""
    text = _REF.sub("•••", _WORDS.sub(r"\1•••", _BLOCK.sub(r"\1", text)))
    for rule, to in (*_ALWAYS, *more):
        text = rule.sub(to, text)
    text = _CALL.sub("••• (", text)
    return _CARRY.sub("•••", _CARRY.sub("•••", text))


def knows(text: str, known) -> bool:
    """Чи є в тексті точне значення, яке знає ядро."""
    return any(isinstance(k, str) and len(k) >= 6 and k in text for k in known)


def _told(text: str, known, more=()) -> bool:
    """Чи видно секрет у самому тексті."""
    if knows(text, known) or _SETS.search(_REF.sub("•••", text)):
        return True
    text = _calm(text, more)
    return bool(_COMMANDS.search(text)) or chat_text.mask(text) != text


def _label(value: dict) -> list[tuple[str, str]]:
    """Поля, які називають сусіднє: {"name": "DB_PASSWORD", "value": …}, {"path": ["wifi", "password"], …}."""
    out = []
    for k in _WHAT:
        n = value.get(k)
        n = n.get("name") if isinstance(n, dict) else n[-1] if isinstance(n, (list, tuple)) and n else n
        if k == "path" and isinstance(n, str):
            n = re.split(r"[\\/.]", n)[-1]             # «/mqtt/password», «mqtt.password»
        if _names(n):
            out.append((k, n))
    return out


def _pairs(value, under: bool = False) -> bool:
    """Поле, назване паролем (і все в ньому), або пара «назва — значення» в сусідніх полях."""
    if isinstance(value, dict):
        what = _label(value)
        # «Token Ring» у полі name чи файл «docs/token» — ще не назва секрету для тексту поруч, а «DB_PASSWORD» — назва.
        sure = any(k not in ("name", "key", "path") or k != "path" and not re.search(r"\s", n) or k == "path" and isinstance(value[k], (list, tuple)) for k, n in what)
        near = () if not what else (*_VALUE, *_TYPED) if sure else _VALUE
        for k, v in value.items():
            named = under or _names(str(k)) or k in near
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
    more = _kind(data)
    return any(_told(x, known, more) for x in dict.fromkeys((*texts, keys, *(v for _k, v in fields), *_rows(data))) if x)


def secret_file(data) -> bool:
    """Запис у файл, де тримають паролі й ключі: саме значення без назви поруч нічим себе не видає."""
    if any(_FILE.search(str(x)) for x in getattr(data, "paths", ())):
        return True
    if isinstance(data, (list, tuple)):
        return any(secret_file(x) for x in data)
    if not isinstance(data, dict):
        return False
    if any(secret_file(x) for x in data.values() if isinstance(x, (dict, list, tuple))):
        return True
    if any(k in data for k in _BODY) and any(isinstance(data.get(k), str) and _FILE.search(data[k].strip()) for k in _WHERE):
        return True
    return isinstance(data.get("command"), str) and any(_FILE.search(m) for m in _INTO.findall(data["command"]))

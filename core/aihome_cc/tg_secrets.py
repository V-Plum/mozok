"""Чи є в запиті агента секрет — перш ніж він піде до Telegram (AH-305).

chat_text.mask шукає секрети в тексті, яким його пишуть люди й програми. Розкладене по рядках чи з позначками «│» для нього вже не
те, тому дивимось на дані так, як вони є: кожне значення, назву разом зі значенням, перелік одним рядком, увесь виклик як JSON.
"""
from __future__ import annotations
import json
import re

from . import chat_text

MAX_RAW, MAX_BUILT = 60_000, 200_000      # знаків: більше в повідомлення однаково не влізе, а перевіряти довго
_NAME = re.compile(r"(?i)[^\w]*(?:" + chat_text._NAME + r")[^\w]*")
_FILE = re.compile(r"(?i)(?:^|[\\/])(?:[^\\/]*(?:secret|credential|passw(?:or)?d|token)[^\\/]*|\.env(?:\.[^\\/]*)?|[^\\/]*\.(?:env|pem|key|p12|pfx|p8|pass|ppk|kdbx|jks)|id_(?:rsa|dsa|ecdsa|ed25519)[^\\/]*|\.(?:netrc|pgpass|npmrc|pypirc|htpasswd|git-credentials))$")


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


def _views(value):
    """Ті самі дані так, як секрет у них впізнати найлегше."""
    if isinstance(value, dict):
        plain = [v for v in value.values() if isinstance(v, (str, int, float)) and not isinstance(v, bool)]
        if len(plain) > 1:                        # {"name": "DB_PASSWORD", "value": "…"} — у будь-якому порядку й під будь-якими назвами
            for v in plain:
                if isinstance(v, str) and len(v) <= 120 and _NAME.fullmatch(v):
                    yield from (f"{v}: {x}" for x in plain if x is not v)
    elif isinstance(value, (list, tuple)):
        if value and all(isinstance(v, (str, int, float)) for v in value):
            yield " ".join(str(v) for v in value)      # ["--password", "…"]
    for v in value.values() if isinstance(value, dict) else value if isinstance(value, (list, tuple)) else ():
        yield from _views(v)


def holds_secret(data, known=(), *texts: str) -> bool:
    fields = leaves(data)
    named = "\n".join(re.sub(r"\[\d+\]", "", key)[-200:] + ": " + value for key, value in fields)
    if sum(map(len, texts)) > 2 * MAX_BUILT:
        raise TooBig
    seen = set()
    for text in (*texts, named, json.dumps(data, ensure_ascii=False, default=str), *(v for _k, v in fields), *_views(data)):
        if text not in seen and chat_text.mask(text, known) != text:
            return True
        seen.add(text)
    return False


def secret_file(data) -> bool:
    """Файл, у якому тримають паролі й ключі: саме значення без назви поруч нічим себе не видає."""
    return isinstance(data, dict) and any(_FILE.search(str(data.get(k) or "")) for k in ("file_path", "notebook_path", "move_to")) \
        or any(_FILE.search(str(x)) for x in getattr(data, "paths", ()))

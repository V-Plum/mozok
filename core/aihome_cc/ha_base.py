"""Спільне для інструментів Home Assistant (AH-184): відмови з текстом для агента й розбір параметрів."""
from __future__ import annotations
import hashlib
import json
import re

import yaml

KINDS = {"automation": "автоматизація", "script": "скрипт", "scene": "сцена"}


class HaToolError(Exception):
    """Відмова з текстом для агента."""


class NotLoaded(HaToolError):
    """Home Assistant не завантажив записаний текст; попередній уже повернуто."""


class Refused(HaToolError):
    """Home Assistant відповів, але текст для редагування не віддав (наприклад, у automations.yaml є `!secret`)."""


class Stale(HaToolError):
    """Текст змінили, поки запис чекав: нічого не записано."""


class Unsure(HaToolError):
    """Home Assistant замовк посередині запису: що там зараз, невідомо."""


def _no(text: str):
    raise HaToolError(text)


def _s(args: dict, key: str, optional: bool = False, limit: int = 300) -> str:
    v = args.get(key)
    if v is None and optional:
        return ""
    if not isinstance(v, str) or (not v.strip() and not optional) or len(v) > limit:
        _no(f"Параметр «{key}»: потрібен рядок до {limit} символів.")
    return v.strip()


def _n(args: dict, key: str, default, low, high):
    v = args.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        _no(f"Параметр «{key}»: потрібне число.")
    return max(low, min(v, high))


def _kind(args: dict) -> str:
    k = _s(args, "kind")
    if k not in KINDS:
        _no("Параметр «kind»: automation, script або scene.")
    return k


def _entity(v: str) -> str:
    v = v.strip().lower()
    if not re.fullmatch(r"[a-z_0-9]+\.[a-z0-9_]+", v):
        _no(f"«{v}» не схоже на id сутності. Знайдіть її через ha_states.")
    return v


def _name(s: dict) -> str:
    return (s.get("attributes") or {}).get("friendly_name") or s["entity_id"]


def _cid(args: dict, optional: bool = False) -> str:
    v = _s(args, "id", optional)
    if v and not re.fullmatch(r"[A-Za-z0-9_\-]{1,120}", v):
        _no("Параметр «id»: беріть його з ha_configs.")
    return v


def _dump(c) -> str:
    return yaml.safe_dump(c, allow_unicode=True, sort_keys=False, width=110).strip()


def _hash(c) -> str:
    return hashlib.sha256(json.dumps(c, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16] if c is not None else ""


def _title(cfg: dict) -> str:
    return str(cfg.get("alias") or cfg.get("name") or "без назви")[:120]


def _slug(text: str) -> str:
    table = dict(zip("абвгґдежзиіїйклмнопрстуфхцчшщьюяє", "a b v h g d e zh z y i i i k l m n o p r s t u f kh ts ch sh shch _ iu ia ie".split()))
    s = "".join(table.get(c, c) for c in text.lower()).replace("_", " ")
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:60] or "script"

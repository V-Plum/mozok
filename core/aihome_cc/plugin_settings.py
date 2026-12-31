"""Налаштування плагіна (AH-189): опис полів у plugin.yaml → форма у вікні → config.yaml, plugins.settings.<id>.

    settings:
      - {key: limit, title: Поріг, type: number, default: 15, min: 1, max: 99, unit: "%", hint: …}
      - {key: host, title: Адреса, type: text, required: true}
      - {key: loud, title: Докладно, type: flag, default: false}
      - {key: kind, title: Що стежити, type: choice, default: door, options: [{value: door, title: Двері}, …]}

Описові перевірки беруть значення підстановкою "{settings.limit}", код — через api.settings. Секретів тут не тримають:
config.yaml лежить відкритим текстом, тож поле з назвою на кшталт password плагін не завантажить."""
from __future__ import annotations

import re

TYPES = ("text", "number", "flag", "choice")
MAX_FIELDS, MAX_TEXT = 30, 500
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_SECRET = re.compile(r"(^|_)(password|passwd|secret|token|api_?key)(_|$)")
_USE = re.compile(r"\{settings\.([^{}]*)\}")


class SettingsError(ValueError):
    pass


def fields(manifest: dict) -> list[dict]:
    """Перевірений опис полів; помилка в описі — помилка плагіна, а не порожня форма."""
    raw = manifest.get("settings") or []
    if not isinstance(raw, list) or len(raw) > MAX_FIELDS:
        raise SettingsError(f"settings у plugin.yaml — перелік до {MAX_FIELDS} полів")
    out: list[dict] = []
    for f in raw:
        key = str(f.get("key") or "") if isinstance(f, dict) else ""
        if not _KEY.match(key) or any(x["key"] == key for x in out):
            raise SettingsError(f"налаштування «{key}»: key — свій для кожного поля, малі латинські літери, цифри, підкреслення")
        if _SECRET.search(key):
            raise SettingsError(f"налаштування «{key}»: паролі й токени тут зберігати не можна")
        kind = str(f.get("type") or "text")
        if kind not in TYPES or not f.get("title"):
            raise SettingsError(f"налаштування «{key}»: потрібні title і type ({', '.join(TYPES)})")
        row = {"key": key, "title": str(f["title"]), "type": kind, "hint": str(f.get("hint") or ""), "unit": str(f.get("unit") or ""),
               "required": f.get("required") is True, "whole": f.get("whole") is True, "min": None, "max": None, "options": []}
        if kind == "number":
            for k in ("min", "max"):
                if f.get(k) is not None:
                    row[k] = _number(row, f[k])
            if None not in (row["min"], row["max"]) and row["min"] > row["max"]:
                raise SettingsError(f"налаштування «{key}»: min більший за max")
        if kind == "choice":
            for o in f["options"] if isinstance(f.get("options"), list) else []:
                o = o if isinstance(o, dict) else {"value": o}
                if not isinstance(o.get("value"), str) or not o["value"] or o["value"] != o["value"].strip():      # on і off без лапок YAML читає як логічні
                    raise SettingsError(f"налаштування «{key}»: значення в options — рядки в лапках")
                row["options"].append({"value": o["value"], "title": str(o.get("title") or o["value"])})
            if not row["options"]:
                raise SettingsError(f"налаштування «{key}»: немає options")
        first = {"text": "", "number": None, "flag": False, "choice": row["options"][0]["value"] if row["options"] else ""}[kind]
        row["default"] = first if f.get("default") is None else _value(row, f["default"])
        if row["default"] is None and not row["required"]:
            raise SettingsError(f"налаштування «{key}»: число без default має бути required")
        out.append(row)
    return out


def _number(f: dict, v) -> int | float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not abs(v) < 1e15:      # і nan, і нескінченність
        raise SettingsError(f"«{f['title']}»: потрібне число.")
    if f["whole"] and v != int(v):
        raise SettingsError(f"«{f['title']}»: потрібне ціле число.")
    return v


def _value(f: dict, v):
    if f["type"] == "number":
        n = _number(f, v)
        if (f["min"] is not None and n < f["min"]) or (f["max"] is not None and n > f["max"]):
            raise SettingsError(f"«{f['title']}»: число поза межами ({_limits(f)}).")
        return int(n) if f["whole"] else n
    if f["type"] == "flag":
        if not isinstance(v, bool):
            raise SettingsError(f"«{f['title']}»: так або ні.")
        return v
    if not isinstance(v, str) or len(v) > MAX_TEXT or re.search(r"[\x00-\x1f\x7f]", v):
        raise SettingsError(f"«{f['title']}»: рядок до {MAX_TEXT} знаків.")
    if f["type"] == "choice" and v not in [o["value"] for o in f["options"]]:
        raise SettingsError(f"«{f['title']}»: такого варіанта немає.")
    return v.strip()


def _limits(f: dict) -> str:
    return "–".join("…" if f[k] is None else f"{f[k]:g}" for k in ("min", "max"))


def _empty(v) -> bool:
    return v is None or v == ""


def _stored(f: dict, v):
    """Записане в config.yaml руками: число в лапках чи без них — те саме число."""
    if f["type"] == "number" and isinstance(v, str):
        try:
            v = float(v) if re.search(r"[.eE]", v) else int(v)
        except ValueError:
            pass
    elif f["type"] == "text" and isinstance(v, (int, float)) and not isinstance(v, bool):
        v = str(v)
    return _value(f, v)


def values(fs: list[dict], stored) -> dict:
    """Чинні значення: збережене, а де його немає чи воно вже не підходить (плагін оновився) — типове."""
    stored, out = stored if isinstance(stored, dict) else {}, {}
    for f in fs:
        out[f["key"]] = f["default"]
        if stored.get(f["key"]) is not None:
            try:
                out[f["key"]] = _stored(f, stored[f["key"]])
            except SettingsError:
                pass
    return out


def unfit(fs: list[dict], stored) -> list[str]:
    """Ключі полів, збережене значення яких не підходить: людина має побачити, що діє типове."""
    stored, out = stored if isinstance(stored, dict) else {}, []
    for f in fs:
        if stored.get(f["key"]) is not None:
            try:
                _stored(f, stored[f["key"]])
            except SettingsError:
                out.append(f["key"])
    return out


def current(config, pid: str, fs: list[dict]) -> dict:
    """Що бачить код плагіна: описані поля — перевірені й з типовими, решта рядків config.yaml — як записано."""
    stored = config.get(f"plugins.settings.{pid}")
    stored = stored if isinstance(stored, dict) else {}
    return {**stored, **values(fs, stored)}


def save(config, pid: str, fs: list[dict], given: dict) -> list[str]:
    """Записати змінені поля, решту config.yaml лишити як є; повертає назви полів, що змінились."""
    new, was = clean(fs, given), current(config, pid, fs)
    stored = config.get(f"plugins.settings.{pid}")
    odd = unfit(fs, stored)                    # непридатне замінюємо й тоді, коли людина погодилась на типове
    changed = [f for f in fs if f["key"] in new and (new[f["key"]] != was[f["key"]] or f["key"] in odd)]
    if changed:
        config.set(f"plugins.settings.{pid}", {**(stored if isinstance(stored, dict) else {}), **{f["key"]: new[f["key"]] for f in changed}})
    return [f["title"] for f in changed]


def missing(fs: list[dict], vals: dict) -> list[str]:
    return [f["title"] for f in fs if f["required"] and _empty(vals.get(f["key"]))]


def need(fs: list[dict], vals: dict) -> None:
    gaps = missing(fs, vals)
    if gaps:
        raise SettingsError("Спершу заповніть налаштування: " + ", ".join(gaps))


def clean(fs: list[dict], given: dict) -> dict:
    """Те, що прийшло з форми: лише відомі поля, кожне перевірене."""
    known = {f["key"]: f for f in fs}
    if not known:
        raise SettingsError("У цього плагіна немає налаштувань.")
    if not given or set(given) - set(known):
        raise SettingsError("Форма застаріла: відкрийте налаштування ще раз.")
    out = {}
    for k, v in given.items():
        f = known[k]
        if f["type"] == "number" and v is None:
            raise SettingsError(f"«{f['title']}»: потрібне число.")
        out[k] = _value(f, v)
        if f["required"] and _empty(out[k]):
            raise SettingsError(f"«{f['title']}»: не може бути порожнім.")
    return out


def fill(node, vals: dict):
    """Підставити {settings.x} в описову перевірку. Рядок із самої підстановки стає значенням свого типу."""
    if isinstance(node, dict):
        return {k: fill(v, vals) for k, v in node.items()}
    if isinstance(node, list):
        return [fill(v, vals) for v in node]
    if not isinstance(node, str):
        return node

    def one(m) -> str:
        return str(get(m[1]))

    def get(key: str):
        if key not in vals:
            raise SettingsError(f"підстановка {{settings.{key}}}: такого налаштування немає")
        return vals[key]
    m = _USE.fullmatch(node)
    return get(m[1]) if m else _USE.sub(one, node)

"""Mozok: зміни файлів агента як диф «було / стало» (AH-224).

Агент править файли інструментами Edit, Write, MultiEdit, NotebookEdit. Для показу — у стрічці розмови й у запиті
дозволу — ядро зводить їхні дані до рядків уніфікованого дифу: власник бачить, що саме зміниться, а не сирий JSON.

У диф потрапляє лише те, що надіслав сам агент. Файл на диску читається тільки щоб знайти номери рядків і
порахувати входження (Edit); його вміст у стрічку не йде ніколи: Write поверх наявного файла показує новий вміст
і позначку «замінює файл», а не старі рядки — інакше запит на запис у файл із секретами вивів би їх у розмову
ще до рішення власника. Великий, двійковий, мережевий чи недоступний файл — без номерів рядків.
"""
from __future__ import annotations

import difflib
import os

MAX_LINES = 200          # довший диф обрізається; скільки рядків не показано — у полі more
MAX_WIDTH = 400          # довший рядок обрізається (поле cut — тоді вікно показує ще й сирі дані інструмента)
MAX_READ = 512 * 1024    # більший файл не читаємо
MAX_DIFF = 200 * 1024    # більші фрагменти не порівнюємо рядок до рядка (difflib квадратичний): просто «−» і «+»
MAX_DIFF_LINES = 4000
TOOLS = ("Edit", "MultiEdit", "Write", "NotebookEdit")


def _full(path: str, cwd: str) -> str | None:
    """Повний шлях до локального файла; мережеві шляхи не чіпаємо — мертвий сервер повісив би читача потоку CLI."""
    full = path if os.path.isabs(path) else os.path.join(cwd or "", path)
    return None if full.replace("/", "\\").startswith("\\\\") else full


def _read(path: str, cwd: str) -> str | None:
    try:
        full = _full(path, cwd)
        if full is None or not os.path.isfile(full) or os.path.getsize(full) > MAX_READ:
            return None
        with open(full, "rb") as f:
            raw = f.read()
        if b"\0" in raw:
            return None
        return raw.decode("utf-8").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def _exists(path: str, cwd: str) -> bool:
    try:
        full = _full(path, cwd)
        return full is not None and os.path.isfile(full)
    except (OSError, ValueError):
        return False


def _added(text: str) -> list[str]:
    rows = text.replace("\r\n", "\n").split("\n")
    if len(rows) > 1 and rows[-1] == "":      # кінцевий перенос рядка — не окремий порожній рядок
        rows.pop()
    return ["+" + r for r in rows]


def _hunks(old: str, new: str, at: int = 0) -> list[str]:
    """Рядки дифу без заголовка файлів; `at` — на скільки рядків фрагмент зсунутий від початку файла."""
    if not old:
        return [f"@@ -{at + 1} +{at + 1} @@"] + _added(new)
    a, b = old.split("\n"), new.split("\n")
    if len(old) + len(new) > MAX_DIFF or len(a) + len(b) > MAX_DIFF_LINES:
        return [f"@@ -{at + 1} +{at + 1} @@"] + ["-" + x for x in a] + ["+" + x for x in b]
    out = []
    for ln in difflib.unified_diff(a, b, lineterm="", n=3):
        if ln.startswith(("---", "+++")) and not out:
            continue
        if ln.startswith("@@"):
            try:
                x, y = ln.split()[1:3]
                ln = f"@@ -{int(x[1:].split(',')[0]) + at} +{int(y[1:].split(',')[0]) + at} @@"
            except (ValueError, IndexError):
                ln = "@@"
        out.append(ln)
    return out


def edits_of(name: str, data: dict) -> list[dict] | None:
    """Правки виклику Edit чи MultiEdit, рядки — з «\\n»; None — дані не розібрано."""
    edits = data.get("edits") if name == "MultiEdit" else [data]
    if not isinstance(edits, list):
        return None
    out = []
    for e in edits:
        old, new = (e.get("old_string"), e.get("new_string")) if isinstance(e, dict) else (None, None)
        if not isinstance(old, str) or not isinstance(new, str):
            return None
        out.append({"old_string": old.replace("\r\n", "\n"), "new_string": new.replace("\r\n", "\n"), "replace_all": e.get("replace_all") is True})
    return out


def spots(name: str, data: dict, cwd: str = "") -> dict:
    """Що каже диск, без жодного слова з файла. Write: {"exists"}; Edit і MultiEdit: {"at": [рядок, з якого почнеться правка, або None],
    "times": [скільки таких місць]}. Агенти з власним користувачем: те саме виконує їхній бік (agent_place/files.py)."""
    path = data.get("file_path") or data.get("notebook_path")
    if name == "Write":
        return {"exists": _exists(path, cwd)}
    body, at, times = _read(path, cwd), [], []
    for e in edits_of(name, data) or []:
        old, new = e["old_string"], e["new_string"]
        pos = body.find(old) if body is not None and old and old != new else -1
        at.append(body.count("\n", 0, pos) if pos >= 0 else None)
        times.append(body.count(old) if pos >= 0 else 0)
        if pos >= 0:                  # наступна правка того самого виклику бачить уже змінений текст
            body = body.replace(old, new) if e["replace_all"] else body[:pos] + new + body[pos + len(old):]
    return {"at": at, "times": times}


def for_tool(name: str, data, cwd: str = "", look=spots) -> dict | None:
    """Диф для виклику інструмента або None, якщо це не правка файла чи дані не розібрано.

    Повертає {"path", "lines", "added", "removed", "more", "cut", "new", "replaces", "everywhere"}: рядки починаються
    з «+», «-», пробілу або «@@». `replaces` — Write поверх наявного файла; `everywhere` — replace_all: скільки
    входжень зміниться (0 — невідомо), показано перше. look — хто дивиться на диск; чого він не сказав, того немає:
    номерів рядків — у правки, а Write тоді з позначкою «може замінити файл» (`unsure`)."""
    if name not in TOOLS or not isinstance(data, dict):
        return None
    path = data.get("file_path") or data.get("notebook_path") or ""
    if not isinstance(path, str) or not path:
        return None
    lines: list[str] = []
    fresh = replaces = unsure = False
    everywhere = None
    if name == "Write":
        new = data.get("content")
        if not isinstance(new, str):
            return None
        exists = look(name, data, cwd).get("exists")
        replaces, fresh, unsure = exists is True, exists is False, exists is None
        lines = _added(new)
    elif name == "NotebookEdit":
        new = data.get("new_source")
        if not isinstance(new, str):
            return None
        lines = _added(new)
    else:
        edits = edits_of(name, data)
        if edits is None:
            return None
        seen = look(name, data, cwd)
        for k, e in enumerate(edits):
            old, new, at = e["old_string"], e["new_string"], (seen.get("at") or {k: None})[k]
            if old == new:
                continue
            if e["replace_all"]:
                everywhere = (everywhere or 0) + (seen["times"][k] if "times" in seen else 0)
            if at is not None:
                lines += _hunks(old, new, at)
            else:                         # файла немає або в ньому такого тексту не знайдено: без номерів рядків
                lines += ["@@"] + [x for x in _hunks(old, new) if not x.startswith("@@")]
    out = _shape(path, lines, fresh, replaces, everywhere)
    if out and unsure:
        out["unsure"] = True
    return out


def from_patch(path: str, kind: str, diff) -> dict | None:
    """Те саме для правки Codex (AH-237): він подає вже готовий диф (для нового файла — його вміст).
    Вилучений файл показуємо без вмісту: це дані з диска, а не слова агента."""
    if not isinstance(diff, str) or not path or kind == "delete":
        return None
    if kind == "add":
        return _shape(path, _added(diff), True)
    lines, body = [], False
    for ln in diff.replace("\r\n", "\n").split("\n"):
        body = body or ln.startswith("@@")
        if body and ln[:1] in ("+", "-", " ", "@"):
            lines.append(ln)
    return _shape(path, lines, False)


def _shape(path: str, lines: list[str], fresh: bool, replaces: bool = False, everywhere: int | None = None) -> dict | None:
    if not any(x[:1] in "+-" and not x.startswith(("@@",)) for x in lines):
        return None
    added = sum(1 for x in lines if x.startswith("+"))
    removed = sum(1 for x in lines if x.startswith("-"))
    more = max(0, len(lines) - MAX_LINES)
    shown = lines[:MAX_LINES]
    out = {"path": path, "lines": [x if len(x) <= MAX_WIDTH else x[:MAX_WIDTH] + "…" for x in shown],
           "added": added, "removed": removed, "more": more, "new": fresh}
    if any(len(x) > MAX_WIDTH for x in shown):
        out["cut"] = True
    if replaces:
        out["replaces"] = True
    if everywhere is not None:
        out["everywhere"] = everywhere
    return out

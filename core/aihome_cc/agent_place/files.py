"""Що ядро питає про файли агентів для показу (AH-329): назви для підказок через @ і місця правок для номерів рядків.

Вмісту файлів той бік не передає ніколи, а з відповіді беремо лише те, чим не можна ввести власника в оману: «файл є» і номер рядка.
"""
from __future__ import annotations

from .. import difftext, mentions
from .place import Place

WALK = mentions.WALK_SEC + 10
MAX_DATA = 10 ** 6                   # більшу правку показуємо без номерів рядків


def names(place: Place, cwd: str) -> list[str]:
    got = place.once("files", WALK, cwd=cwd)
    return [x for x in got[:mentions.MAX_FILES] if isinstance(x, str) and mentions.fit(x)] if isinstance(got, list) else []


def spots(place: Place, name: str, data: dict, cwd: str) -> dict:
    """Як difftext.spots, але exists — True або None: «файла немає» з того боку нічого не доводить; кількості входжень не беремо."""
    path = data.get("file_path") or data.get("notebook_path")
    if name == "Write":
        ask = {"file_path": path}
    else:
        edits = difftext.edits_of(name, data) or []
        if sum(len(e["old_string"]) + len(e["new_string"]) for e in edits) > MAX_DATA:
            return {}
        name, ask = "MultiEdit", {"file_path": path, "edits": edits}
    try:
        got = place.aside.ask("spots", name=name, data=ask, cwd=cwd)
    except OSError:
        return {}
    if not isinstance(got, dict):
        return {}
    if name == "Write":
        return {"exists": True if got.get("exists") is True else None}
    at = got.get("at")
    good = lambda n: n is None or type(n) is int and 0 <= n <= difftext.MAX_READ      # noqa: E731
    return {"at": at} if isinstance(at, list) and len(at) == len(edits) and all(map(good, at)) else {}

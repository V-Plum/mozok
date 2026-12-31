"""Недоступні сутності прогону — за інтеграціями (AH-293): «solarman: Інвертор — 45, зазвичай повертаються за 7 хв».

Чия сутність, каже реєстр Home Assistant. Окремої пам'яті про інтеграції немає: їхній час складається з вивчених часів їхніх
сутностей (ha_ops_settle.py), тож нова сутність відомої інтеграції чекає стільки ж, скільки решта.
"""
from __future__ import annotations

STUCK = ("setup_retry", "setup_error")        # інтеграція не піднялась, і сама по собі вже навряд чи підніметься


def owners(ha) -> dict[str, tuple[str, str]]:
    """{сутність: (id запису інтеграції або "", платформа)}."""
    return {e["entity_id"]: (e.get("config_entry_id") or "", e.get("platform") or "") for e in ha.registry()}


def usual(times: list[float], limit: float) -> float | None:
    """Час інтеграції з часів її сутностей: найдовший звичний. Більшість не вкладається в limit — не вкладається й вона."""
    if not times:
        return None
    good = [t for t in times if t <= limit]
    return max(good) if len(good) * 2 >= len(times) else max(times)


def group(entities: list[str], owner: dict, entries: dict, time_of, limit: float) -> list[dict]:
    """time_of(ключ) → звичний час інтеграції; ключ — перше непорожнє з пари власника. Сутності поза реєстром — id і name порожні."""
    book: dict[str, dict] = {}
    for e in entities:
        entry, platform = owner.get(e, ("", ""))
        key = entry or platform
        book.setdefault(key, {"id": entry or None, "name": (entries.get(entry) or {}).get("name") or platform, "entities": []})["entities"].append(e)
    for key, g in book.items():
        t = time_of(key) if key else None
        g["typical"], g["slow"] = (round(t) if t is not None and t <= limit else None), t is not None and t > limit
    return sorted(book.values(), key=lambda g: (not g["name"], -len(g["entities"]), g["name"]))


def narrow(groups: list[dict], left: list[str]) -> list[dict]:
    """Лишити в групах те, що ще не повернулось."""
    keep = set(left)
    out = [dict(g, entities=[e for e in g["entities"] if e in keep]) for g in groups]
    return [g for g in out if g["entities"]]


def stuck(rep: dict, listed: list[dict]) -> list[str]:
    """Інтеграції зі звіту, які так і не завантажились, а перезавантажити їх можна."""
    ours = {g["id"] for g in rep.get("groups") or []} | {x.get("id") for x in rep.get("entries") or []}
    return [e["entry_id"] for e in listed if e["entry_id"] in ours and e["state"] in STUCK and e.get("supports_unload") and not e.get("disabled_by")]

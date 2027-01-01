"""Світло на пряме прохання власника в Telegram — без другого питання (AH-351).

Людина щойно сама це написала, тож картка з тим самим зайва. Але лише поки все звичайне: названі світильники, ввімкнути чи вимкнути,
у словах власника йдеться саме про світло, і за ним нічого не стоїть — ні автоматизації, яку воно запустить, ні реле, що лише
прикидається світильником. Не вдалося перевірити — питаємо, як про будь-яку зміну.
"""
from __future__ import annotations
import re

from . import foresee, ha_tools

SERVICES = ("light.turn_on", "light.turn_off", "light.toggle")
WRAPPERS = ("switch_as_x", "template", "")      # за таким «світильником» може бути що завгодно; "" — у реєстрі його немає, тож не знаємо
_LIGHT = re.compile(r"\b(світл(?!ан)|освітлен|ламп|люстр|торшер|нічник|підсвіт|гірлянд|темн|яскрав|lights?\b|lamp|led\b|bright|dim|dark)", re.I)
# Запитання, заперечення й подяка — не прохання ввімкнути: сумнів вирішує картка.
_NOT = re.compile(r"\?|\b(не|ні|що|чому|коли|хто|чи|скільки|де|як|як(ий|а|е|і|у)|дякую|досить|годі|перестань(те)?|"
                  r"not|no|never|stop|what|which|why|when|who|where|how|is|are|thanks?)\b|n't\b", re.I)


def about(text: str, names: list[str]) -> bool:
    """Чи власник просить про світло: загальним словом або назвою світильника чи його кімнати («у вітальні»)."""
    if _NOT.search(text):
        return False
    if _LIGHT.search(text):
        return True
    said = {w[:5] for w in re.findall(r"\w{4,}", text.lower())}
    return bool(said) and all(said & {w[:5] for w in re.findall(r"\w{4,}", n.lower())} for n in names)


def behind(rows: dict, ids: list[str]) -> set[str]:
    """Самі світильники й усе, що в їхніх групах, на будь-якій глибині."""
    seen, todo = set(), list(ids)
    while todo:
        e = todo.pop()
        if e not in seen:
            seen.add(e)
            kids = ((rows.get(e) or {}).get("attributes") or {}).get("entity_id")
            todo += [str(k) for k in kids] if isinstance(kids, (list, tuple)) else []
    return seen


def plain(facade, clean: dict, summary: str, text: str) -> bool:
    ids = clean.get("entities") or []
    if clean.get("service") not in SERVICES or not ids or summary.startswith("⚠") or not all(str(e).startswith("light.") for e in ids):
        return False
    try:
        reg, rows = ha_tools._registry(), {s["entity_id"]: s for s in ha_tools._states()}
        names = {e: str((rows[e].get("attributes") or {}).get("friendly_name") or "") for e in ids if e in rows}
        if any(not e.startswith("light.") or (reg.get(e) or {}).get("platform", "") in WRAPPERS for e in behind(rows, ids)):
            return False
        return about(text, [f"{names.get(e, '')} {(reg.get(e) or {}).get('area', '')}" for e in ids]) and foresee.quiet(facade, clean)
    except Exception as e:                    # noqa: BLE001 — не перевірили: хай вирішує людина
        facade.assistant.log.info("помічник: світло не перевірено, питаємо: %r", e)
        return False

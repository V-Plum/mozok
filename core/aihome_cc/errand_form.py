"""Опис доручення з вікна чи файла: лише відомі поля, перевірені, з обов'язковим бюджетом."""
from __future__ import annotations
import os
import re

from . import agent_roles, errand_agent
from .agents import DEFAULT_CWD, AgentError
from .chats import ChatError, budget_of
from .jobs import _DAYS, _weekly

MAX_PROMPT = 4000
DEFAULT_BUDGET = {"minutes": 20, "steps": 60}
ERRAND_BUDGET = {"minutes": 120, "steps": 500, "limit": 100}     # стеля бюджету доручення: фонова робота — під тіснішими межами


class ErrandError(AgentError):
    """Помилка з текстом для людини."""


def _hhmm(v) -> str:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(v).strip())
    if not m or not (0 <= int(m[1]) < 24 and 0 <= int(m[2]) < 60):
        raise ValueError(v)
    return f"{int(m[1]):02d}:{m[2]}"


def clean(raw: dict, exists=os.path.isdir, offer=None, was: dict | None = None) -> dict:
    """Опис доручення з того, що надіслало вікно: лише відомі поля, перевірені. Хибне — ErrandError.
    was — записане раніше; offer(provider, model) → (моделі, зусилля); None — моделі Codex не звіряються (спитати його можна не завжди)."""
    if not isinstance(raw, dict):
        raise ErrandError("Доручення: очікується опис із назвою, підказкою й розкладом.")
    title = " ".join(str(raw.get("title") or "").split())[:60]
    prompt = str(raw.get("prompt") or "").strip()
    if not title:
        raise ErrandError("Дайте дорученню назву.")
    if not prompt:
        raise ErrandError("Напишіть, що агент має зробити.")
    if len(prompt) > MAX_PROMPT:
        raise ErrandError(f"Підказка задовга: до {MAX_PROMPT} символів.")
    out = {"title": title, "prompt": prompt}
    try:
        if raw.get("weekly"):
            day, hhmm = _weekly(str(raw["weekly"]))
            out["weekly"] = f"{_DAYS[day]} {_hhmm(str(raw['weekly']).split()[1])}"
        elif raw.get("daily"):
            out["daily"] = _hhmm(raw["daily"])
        else:
            raise ValueError("no schedule")
    except (ValueError, TypeError, AttributeError) as e:
        raise ErrandError("Розклад: щодня о ГГ:ХХ або день тижня й час.") from e
    cwd = str(raw.get("cwd") or "").strip() or DEFAULT_CWD
    if not exists(cwd):
        raise ErrandError(f"Теки {cwd} немає.")
    out["cwd"] = cwd
    role = str(raw.get("role") or "")
    if not agent_roles.known(role):
        raise ErrandError("Такої ролі немає.")
    if role:
        out["role"] = role
    out.update(errand_agent.clean(raw, offer, was))
    try:
        budget = budget_of(raw.get("budget")) if raw.get("budget") is not None else dict(DEFAULT_BUDGET)
    except ChatError as e:
        raise ErrandError(str(e)) from e
    if not (budget.get("minutes") or budget.get("steps")):
        raise ErrandError("Дорученню потрібна межа часу або кроків на хід: без неї фонова робота може з'їсти ліміт підписки.")
    for key, top in ERRAND_BUDGET.items():
        if budget.get(key, 0) > top:
            raise ErrandError(f"Бюджет доручення: {key} — не більше {top}.")
    out["budget"] = budget
    if raw.get("telegram") is True:            # AH-243: підсумок ще й в особистий чат власника
        out["telegram"] = True
    return out

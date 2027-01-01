"""Хто виконує доручення: Claude Code чи Codex, і з якою моделлю (AH-345).

У записі доручення поле provider є лише тоді, коли це Codex: записи, зроблені до AH-345, його не мають і лишаються за
Claude Code. Інший агент — інша робота, тож сталі дозволи доручення з агентом не переходять (`mark`)."""
from __future__ import annotations
import re

from .agents import EFFORTS, MODELS, AgentError, _pick

PROVIDERS = ("claude", "codex")
_NAME = re.compile(r"[\w.:/-]{1,80}")


def clean(raw: dict, offer=None, was: dict | None = None) -> dict:
    """{provider?, model, effort} з перевіреного опису. Моделі Codex знає лише він сам: без offer приймаємо будь-яку назву,
    а чи вона ще є, видно під час запуску (`still`). was — записане раніше: те, чого людина не міняла, не перевіряємо."""
    provider = raw.get("provider") or "claude"
    if provider not in PROVIDERS:
        raise AgentError("Невідомий провайдер.")
    model, effort = str(raw.get("model") or ""), str(raw.get("effort") or "")
    models, efforts = offer(provider, model) if offer is not None and (model or effort) else ((), ()) if provider == "codex" else (MODELS, EFFORTS)
    if was and (was.get("provider") or "claude", was.get("model") or "", was.get("effort") or "") == (provider, model, effort):
        pass
    elif provider == "codex" and not models:      # переліку немає: Codex не ввійшов або мовчить — це не привід не зберегти доручення
        if any(x and not _NAME.fullmatch(x) for x in (model, effort)):
            raise AgentError("Невідома модель чи зусилля.")
    elif model or effort:
        model, effort = _pick(model, models), _pick(effort, efforts)
    return {**({"provider": provider} if provider != "claude" else {}), "model": model, "effort": effort}


def mark(r: dict) -> str:
    """Чим запис Codex відрізняється у відбитках і печатках; для Claude Code — нічим, тож давні дозволи лишаються чинними."""
    return f"\nagent:{r['provider']}" if r.get("provider") not in (None, "claude") else ""


def named(raw, errands, chats):
    """Вікно не назвало агента: у наявного доручення він лишається, нове дістає того, хто відповідає типово."""
    if not isinstance(raw, dict) or "provider" in raw:
        return raw
    if raw.get("id"):
        with errands._lock:
            provider = errands._get(str(raw["id"])).get("provider")
    else:
        choice = getattr(chats, "choice", None)
        provider = choice.now(str(raw.get("model") or "")) if choice is not None else None
    return {**raw, "provider": provider} if provider else raw


def still(r: dict, reg) -> tuple[str, str]:
    """Модель і зусилля для запуску. Тих, яких у Codex уже немає, не просимо: доручення йде з типовими (`told`).
    Переліку немає — нічого не міняємо: створення розмови само скаже, що з Codex."""
    model, effort = r.get("model") or "", r.get("effort") or ""
    if r.get("provider") != "codex" or not (model or effort) or reg.codex is None:
        return model, effort
    models, _all = reg._offer("codex")
    if not models:
        return model, effort
    model = model if model in models else ""
    return model, effort if effort in reg._offer("codex", model)[1] else ""


def told(r: dict, used: tuple[str, str]) -> str:
    """Слова для стрічки, коли доручення пішло не з тим, що вибрала людина; порожньо — з тим самим."""
    lost = [x for x, now in zip((r.get("model") or "", r.get("effort") or ""), used) if x and not now]
    return f"У Codex уже немає вибраного в дорученні ({', '.join(lost)}): запуск іде з типовим. Виберіть інше в дорученні." if lost else ""


def offers(chats) -> dict:
    """Для вікна: {agents: [{id, models, efforts}], agent — кого пропонувати новому дорученню}."""
    if chats is None:
        return {}
    rows = [{"id": "claude", "models": [{"id": m, "title": m} for m in MODELS], "efforts": list(EFFORTS)}] if chats.exe() else []
    codex = chats.codex.describe() if chats.codex is not None else {}
    if codex.get("available"):
        rows.append({"id": "codex", "models": [{"id": m["id"], "title": m["title"], "efforts": m["efforts"]} for m in codex["models"]], "efforts": codex["efforts"]})
    choice = getattr(chats, "choice", None)
    return {"agents": rows, "agent": choice.shown() if choice is not None else "claude"}

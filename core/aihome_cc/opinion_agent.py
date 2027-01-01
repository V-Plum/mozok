"""Хто дає другу думку (AH-236, AH-347): Claude Code чи Codex, якою моделлю і як його запустити без інструментів.

Перевіряє той агент, який відповідає типово (agent_choice): просити міг інший. Просив той самий — беремо іншу його модель, якщо
відомо, яка просила. Запуск короткий і порожній: ні команд, ні файлів, ні серверів MCP, ні хуків, ні вмінь, ні налаштувань
користувача; розмова на диску не лишається. Подію про будь-яку дію в Codex вважаємо негідною відповіддю, а не думкою."""
from __future__ import annotations
import json

from . import codex_roles, safe_json

NAMES = {"claude": "Claude Code", "codex": "Codex"}
_JSON = ' Answer with one JSON object and nothing else: {"verdict": "fine" | "doubts" | "against", "uk": "...", "en": "..."}.'
_TALK = ("agent_message", "reasoning", "error")      # решта подій `codex exec --json` — дії


def other_model(provider: str, asker: str, model: str, offer=()) -> str:
    """Модель для думки. asker, model — хто просить. Для Codex порожньо — його типова."""
    if provider == "claude":
        return "opus" if asker == "claude" and "sonnet" in model else "sonnet"
    rows = [m for m in offer if isinstance(m, dict) and m.get("id")]
    usual = next((m["id"] for m in rows if m.get("default")), "")
    if asker != "codex" or not rows or (model or usual) != usual:
        return usual
    return next((m["id"] for m in rows if m["id"] != usual), usual)


def codex_argv(exe: str, model: str, prompt: str) -> list[str]:
    off = [x for f in (*codex_roles._OFF, "shell_tool") for x in ("-c", f"features.{f}=false")]
    bare = [x for c in (codex_roles.NO_TYPING, 'web_search="disabled"', "agents.enabled=false", *codex_roles._BARE, 'model_reasoning_effort="low"',
                        "developer_instructions=" + json.dumps(prompt + _JSON)) for x in ("-c", c)]
    return [exe, "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "--json", *off, *bare,
            *(["-m", model] if model else []), "-"]


def codex_answer(out: str) -> dict:
    """Остання відповідь із подій `codex exec --json`."""
    said = ""
    for ln in out.splitlines():
        if not ln.strip().startswith("{"):
            continue
        o = safe_json.loads(ln)
        kind = o.get("type") if isinstance(o, dict) else ""
        if kind in ("error", "turn.failed"):
            raise ValueError("Codex повернув помилку: " + str(o.get("message") or (o.get("error") or {}).get("message") or "")[:200])
        it = o.get("item") if str(kind).startswith("item.") else None
        if isinstance(it, dict):
            if it.get("type") not in _TALK:
                raise ValueError(f"Codex почав дію ({str(it.get('type'))[:40]}), а мав лише відповісти")
            if it["type"] == "agent_message":
                said = str(it.get("text") or "")
    said = said.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
    return safe_json.loads(said)

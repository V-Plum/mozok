"""Хто дає другу думку (AH-236, AH-347): Claude Code чи Codex, якою моделлю і як його запустити без інструментів.

Перевіряє той агент, який відповідає типово (agent_choice): просити міг інший. Просив той самий — беремо іншу його модель, якщо
відомо, яка просила. Запуск короткий і порожній: ні команд, ні файлів, ні серверів MCP, ні хуків, ні вмінь, ні налаштувань
користувача; розмова на диску не лишається. Codex зовсім без інструментів не буває: моделі лишаються її власні (обчислення, правка
файлів, яку відхиляє пісочниця лише для читання). Тож будь-яка спроба дії — вже не думка, а збій."""
from __future__ import annotations
import json

from . import codex_roles, safe_json
from .codex_cli import login_problem
from .codex_rpc import RpcError, Session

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


def codex_login(spawn, exe: str) -> str:
    """Перевірити вхід Codex просто перед запуском: із ключем API думка коштувала б грошей, а не ліміту підписки. Повертає, де Codex
    тримає вхід (cli_auth_credentials_store): налаштувань користувача запуск не читає, а без цього входу не знайшов би."""
    try:
        with Session(spawn, exe, 20.0) as s:
            problem = login_problem(s.call("account/read", {"refreshToken": False}))
            conf = (s.call("config/read", {"cwd": None, "includeLayers": False}) or {}).get("config") or {}
    except RpcError as e:
        raise ValueError(f"Codex не сказав, чи є вхід: {e}") from None
    if problem:
        raise ValueError(problem)
    store = conf.get("cli_auth_credentials_store")
    return store if store in ("file", "keyring", "auto") else ""


def codex_argv(exe: str, model: str, prompt: str, store: str = "") -> list[str]:
    off = [x for f in dict.fromkeys((*codex_roles._OFF, "shell_tool", "hooks")) for x in ("-c", f"features.{f}=false")]
    bare = [x for c in (codex_roles.NO_TYPING, 'web_search="disabled"', 'approval_policy="never"', *([f'cli_auth_credentials_store="{store}"'] if store else []), "agents.enabled=false", *codex_roles._BARE, 'model_reasoning_effort="low"',
                        "developer_instructions=" + json.dumps(prompt + _JSON)) for x in ("-c", c)]
    return [exe, "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "--json", *off, *bare,
            *(["-m", model] if model else []), "-"]


def codex_answer(out: str) -> dict:
    """Остання відповідь із подій `codex exec --json`. Хід має дійти кінця: обірваний — не думка."""
    said, done, trouble = "", False, ""
    for ln in out.splitlines():
        if not ln.strip().startswith("{"):
            continue
        o = safe_json.loads(ln)
        kind = str(o.get("type") or "") if isinstance(o, dict) else ""
        if kind in ("error", "turn.failed"):
            e = o.get("error")
            trouble = str(o.get("message") or (e.get("message") if isinstance(e, dict) else e) or "")[:200] or kind
            if kind == "error":      # так Codex каже й про обрив, після якого з'єднався знову
                continue
            raise ValueError("Codex повернув помилку: " + trouble)
        done = done or kind == "turn.completed"
        it = o.get("item") if kind.startswith("item.") else None
        if isinstance(it, dict):
            if it.get("type") not in _TALK:
                raise ValueError(f"Codex почав дію ({str(it.get('type'))[:40]}), а мав лише відповісти")
            if it["type"] == "agent_message":
                said = str(it.get("text") or "")
    if not done:
        raise ValueError("Codex не довів відповіді до кінця" + (f": {trouble}" if trouble else ""))
    said = said.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
    return safe_json.loads(said)

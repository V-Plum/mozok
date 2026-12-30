"""Mozok: місток дозволів для розмови з агентом (AH-174).

Крихітний MCP-сервер на stdio. Його запускає сам Claude Code (`--mcp-config` + `--permission-prompt-tool
mcp__mozok_ask__ask`): коли агентові потрібен дозвіл на інструмент, CLI викликає `ask`, а цей скрипт передає запит
ядру й чекає, поки власник відповість карткою у вікні Mozok. Без відповіді (ядро зупинене, час вийшов) — відмова.

Адреса ядра, id розмови й одноразовий ключ приходять у змінних середовища; ключ діє лише для цієї розмови і лише
на запит дозволу — нічого схвалити ним не можна.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

WAIT_SEC = 3600          # довше власника не чекаємо: відмова, агент про неї дізнається


def ask_core(args: dict) -> dict:
    url = f"{os.environ['MOZOK_CORE']}/api/v1/chats/{os.environ['MOZOK_CHAT']}/permission"
    body = json.dumps({"tool": args.get("tool_name"), "input": args.get("input"), "tool_id": args.get("tool_use_id")}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "X-Mozok-Chat-Key": os.environ["MOZOK_CHAT_KEY"]})
    try:
        with urllib.request.urlopen(req, timeout=WAIT_SEC + 30) as r:
            ans = json.load(r)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"behavior": "deny", "message": f"Mozok не відповів на запит дозволу ({type(e).__name__}); дію не виконано."}
    if ans.get("allow"):
        # На питання агента (AskUserQuestion) ядро повертає ті самі дані з відповідями власника.
        return {"behavior": "allow", "updatedInput": ans["input"] if isinstance(ans.get("input"), dict) else args.get("input") or {}}
    return {"behavior": "deny", "message": ans.get("message") or "Власник відмовив у цій дії."}


def main() -> int:
    def send(o):
        sys.stdout.write(json.dumps(o) + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        mid, meth = m.get("id"), m.get("method")
        if meth == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": (m.get("params") or {}).get("protocolVersion", "2024-11-05"),
                "capabilities": {"tools": {}}, "serverInfo": {"name": "mozok_ask", "version": "1"}}})
        elif meth == "tools/list":
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [{
                "name": "ask", "description": "Asks the owner in the Mozok window whether a tool call is allowed.",
                "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True}}]}})
        elif meth == "tools/call":
            ans = ask_core((m.get("params") or {}).get("arguments") or {})
            send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": json.dumps(ans, ensure_ascii=False)}]}})
        elif mid is not None:
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
    return 0


if __name__ == "__main__":
    sys.exit(main())

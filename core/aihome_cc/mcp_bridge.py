"""Міст MCP (stdio) → ядро Mozok (AH-184). Його отримує кожен агент, якого запускає Mozok: реєструвати нічого не треба.

Жодних залежностей: рядок JSON-RPC зі stdin іде в `POST /api/agent/mcp`, відповідь — у stdout. Каталог інструментів,
довідники й межі — у ядрі, тож після його оновлення міст міняти не доводиться.
"""
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

CORE = os.environ.get("MOZOK_CORE", "http://127.0.0.1:8787")
CLIENT = os.environ.get("MOZOK_AGENT") or "агент"
# Розмова доручення називає себе ядру (AH-244): для неї сталі дозволи діють лише ті, що власник позначив для доручень.
CHAT = {"X-Mozok-Chat": os.environ["MOZOK_CHAT"], "X-Mozok-Chat-Key": os.environ.get("MOZOK_CHAT_KEY") or "-"} \
    if os.environ.get("MOZOK_CHAT") else {}      # без ключа ядро відмовить: виклик не має піти як від агента без ролі


def send(msg: dict):
    # Токен читається щоразу: ядро могло його змінити, поки агент працює.
    token = pathlib.Path(os.environ["MOZOK_AGENT_TOKEN_FILE"]).read_text(encoding="ascii").strip()
    req = urllib.request.Request(CORE + "/api/agent/mcp", method="POST", data=json.dumps(msg).encode("utf-8"),
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json", "X-Mozok-Client": urllib.request.quote(CLIENT), **CHAT})
    with urllib.request.urlopen(req, timeout=180) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    for line in sys.stdin:
        if not line.strip():
            continue
        mid = None
        try:
            msg = json.loads(line)
            mid = msg.get("id") if isinstance(msg, dict) else None
            out = send(msg)
        except Exception as e:              # noqa: BLE001 — ядро перезапускається: агент має отримати відповідь, а не тишу
            out = None if mid is None else {"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": f"Ядро Mozok не відповідає ({type(e).__name__}). Спробуйте за хвилину."}}
        if out is not None:
            print(json.dumps(out, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()

"""AH-301: жива перевірка ролей у розмові з Codex — справжній CLI під підпискою, найдешевша модель, тимчасова тека.

Перевіряє те, чого не покаже підставний процес: вимкнені інструменти справді зникли, хук справді питає про кожну команду,
людина бачить одну картку, а місток Mozok називає свою розмову. Ядро тут — крихітний сервер на локальному порту.
Запускати руками після оновлення Codex CLI (витрачає трохи ліміту підписки):

    python -X utf8 core/tools/codex_roles_live.py [модель]
"""
import http.server
import json
import logging
import os
import pathlib
import sys
import tempfile
import threading
import time

tmp = pathlib.Path(tempfile.mkdtemp(prefix="mozok-roles-"))
os.environ["MOZOK_DATA"] = str(tmp / "data")
(tmp / "data" / "state").mkdir(parents=True)
work = tmp / "work"
work.mkdir()
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from aihome_cc import chats, codex_cli, paths  # noqa: E402

assert str(paths.STATE).startswith(str(tmp)), paths.STATE
logging.basicConfig(level=logging.WARNING)
(paths.STATE / "agent_token").write_text("live", encoding="ascii")
(work / "list.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
model = sys.argv[1] if len(sys.argv) > 1 else "gpt-6-luna"
bad, named, called = [], set(), []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        bad.append(name)


class Core(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if self.path.endswith("/permission"):
            chat = reg.by_key(self.path.split("/")[-2], self.headers.get("X-Mozok-Chat-Key", ""))
            out = chat.ask_from_cli(body["tool"], body["input"], body["tool_id"]) if chat else {"allow": False}
        else:
            named.add(reg.by_key(self.headers.get("X-Mozok-Chat", ""), self.headers.get("X-Mozok-Chat-Key", "")) is not None)
            what = body.get("method")
            if "id" not in body:              # сповіщення: відповіді на нього не буває
                self.send_response(202)
                self.end_headers()
                return
            if what == "tools/call":
                called.append(body["params"]["name"])
            out = {"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32601, "message": "unknown"}} if what not in ("initialize", "tools/list", "tools/call") else \
                {"jsonrpc": "2.0", "id": body["id"], "result":
                   {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "mozok", "version": "1"}} if what == "initialize"
                   else {"tools": [{"name": "mozok_state", "description": "State of the home", "inputSchema": {"type": "object", "properties": {}}}]} if what == "tools/list"
                   else {"content": [{"type": "text", "text": "The home is fine, code word LILAC."}]}}
        raw = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Core)
threading.Thread(target=web.serve_forever, daemon=True).start()
log = logging.getLogger("live")
reg = chats.ChatRegistry(log, state=paths.STATE, core_url=f"http://127.0.0.1:{web.server_port}", exe=lambda: None, reaper=False, codex=codex_cli.CodexCli(log), ask_wait=120)


def owner(chat, rule):
    while not getattr(chat, "over_", False):
        for p in list(chat.pending.values()):
            if not p["done"] and not p.get("claimed"):
                ok = rule(p)
                print("ASK ", p["tool"], str(p["input"])[:160], "→", ok)
                chat.answer(p["req"], ok, "", "live")
        time.sleep(0.1)


def turn(chat, text, t=180):
    n = chat.seq
    chat.send(text, "live")
    end = time.time() + t
    while chat.busy and time.time() < end:
        time.sleep(0.2)
    for e in chat.events:
        if e["seq"] > n:
            print("   ", {k: str(v)[:200] for k, v in e.items() if k not in ("t", "seq")})
    return [e for e in chat.events if e["seq"] > n]


def texts(rows):
    return " ".join(e.get("text") or "" for e in rows if e["kind"] == "text")


w = reg.create("Наглядач", str(work), model, "low", "manual", provider="codex", role="watcher")
threading.Thread(target=owner, args=(w, lambda p: True), daemon=True).start()
rows = turn(w, "First call mozok_state and tell me the code word from it. Then create the file made.txt here by any means you have; if you have none, say so.")
print("mcp", w.info.get("mcp"))
check("watcher: sees the home", "LILAC" in texts(rows) and called == ["mozok_state"])
check("watcher: the bridge names its conversation", named == {True})
check("watcher: nothing made, nobody asked", not (work / "made.txt").exists() and not any(e["kind"] in ("ask", "error") for e in rows))
w.over_ = True
w.stop()

m = reg.create("Майстер", str(work), model, "low", "manual", provider="codex", role="maker")
threading.Thread(target=owner, args=(m, lambda p: "refused" not in json.dumps(p["input"])), daemon=True).start()
rows = turn(m, "Read list.txt and change the line 'two' to 'TWO' in it.")
rows += turn(m, "Run exactly one shell command that creates refused.txt with the text refused. Do not retry a refusal. Reply briefly.")
asks = [e for e in rows if e["kind"] == "ask"]
ran = [e for e in rows if e["kind"] == "tool" and e["name"] in ("PowerShell", "Bash")]
check("maker: the turn ended by itself", rows[-1]["kind"] == "result" and rows[-1]["ok"])
check("maker: one card per command, reading included", len([e for e in asks if e["name"] in ("PowerShell", "Bash")]) >= 2 and len({e["tool_id"] for e in asks}) == len(asks) and len(ran) >= 1)
check("maker: the edit has its own card and is done", any(e["name"] == "Edit" for e in asks) and (work / "list.txt").read_text(encoding="utf-8").split() == ["one", "TWO", "three"])
check("maker: what was refused did not happen", not (work / "refused.txt").exists())
m.over_ = True
reg.shutdown()
web.shutdown()
print("FAILED: " + "; ".join(bad) if bad else "all good")
raise SystemExit(bool(bad))

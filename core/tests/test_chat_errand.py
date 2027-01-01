"""AH-244: розмова доручення — свій Mozok і лише своя тека."""
import os as _os
import sys, json, pathlib, tempfile, logging
import _env  # noqa: F401 — ізольована тека даних
from _claude_cli import spawn, settle
from aihome_cc import chats as ch

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

log = logging.getLogger("t")

# ---- AH-244: розмова доручення — свій Mozok і лише своя тека ----
import types
edir = pathlib.Path(tempfile.mkdtemp()); (edir / "work").mkdir(); (edir / "other").mkdir()
class Kit:
    def servers(self, agent): return {}                      # ніби Mozok уже зареєстровано в Claude Code окремо
    def claude_args(self): return ["--plugin-dir", "x"]
regE = ch.ChatRegistry(log, state=edir / "state", exe=lambda: "claude.exe", spawn=spawn, ask_wait=0.3, reaper=False)
regE.kit = Kit()
ce = regE.create(title="Доручення", cwd=str(edir / "work")); ce.meta["errand"] = "e1"
plain = regE.create(title="Звичайна", cwd=str(edir / "work"))
ce.key, plain.key = "k" * 24, "p" * 24                     # як після старту: ключ одноразовий, на час життя процесу
av = ce.argv(); conf = json.loads(pathlib.Path(av[av.index("--mcp-config") + 1]).read_text(encoding="utf-8"))["mcpServers"]
check("an errand's conversation loads only Mozok's own servers and its Mozok knows which conversation it is", "--strict-mcp-config" in av and "--allowedTools=mcp__mozok" in av
      and set(conf) == {"mozok_ask", "mozok"} and conf["mozok"]["env"]["MOZOK_CHAT"] == ce.meta["id"] and conf["mozok"]["env"]["MOZOK_CHAT_KEY"] == ce.key
      and conf["mozok"]["env"]["MOZOK_AGENT"] == "Доручення")
gsE, gsP = pathlib.Path(av[av.index("--settings") + 1]), pathlib.Path(plain.argv()[plain.argv().index("--settings") + 1])
check("an errand starts with its own guard file that knows its folder; an ordinary conversation with the common one",
      av.count("--settings") == 1 and "--errand " + __import__("base64").urlsafe_b64encode(str(edir / "work").encode()).decode() in gsE.read_text(encoding="utf-8")
      and gsE != gsP and "--errand" not in gsP.read_text(encoding="utf-8"))
ce.meta["started"] = True; avR = ce.argv(); ce.meta.pop("started")
check("a resumed errand keeps every limit", "--resume" in avR and "--strict-mcp-config" in avR and "--errand" in pathlib.Path(avR[avR.index("--settings") + 1]).read_text(encoding="utf-8"))
stopped = []
ce.stop = lambda why="": stopped.append(1)
ce.errand_run = True
ce.handle({"type": "system", "subtype": "init", "mcp_servers": [{"name": "mozok", "status": "connected"}, {"name": "mozok_ask", "status": "connected"}]})
check("an errand that sees only Mozok's servers goes on", not stopped)
ce.handle({"type": "system", "subtype": "init", "mcp_servers": [{"name": "mozok", "status": "connected"}, {"name": "plugin_x", "status": "connected"}]})
check("an errand that got a foreign MCP server is stopped, with the reason in the feed", settle(lambda: bool(stopped))
      and any(e.get("kind") == "error" and "plugin_x" in e.get("text", "") for e in ce.events))
plain.handle({"type": "system", "subtype": "init", "mcp_servers": [{"name": "plugin_x", "status": "connected"}]})
check("an ordinary conversation may have any servers", len(stopped) == 1)
ce.handle({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "h1", "is_error": True, "content": "PreToolUse:Edit hook error: " + ch.agent_guard.ERRAND_FILES.format(root="X")}]}})
check("a refusal by the errand's hook leaves a note for the owner", any(e.get("kind") == "note" and "не виконав виклик доручення" in e.get("text", "") for e in ce.events))
n_notes = sum(1 for e in plain.events if e.get("kind") == "note")
plain.handle({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "h2", "is_error": True, "content": ch.agent_guard.ERRAND_FILES}]}})
check("the same words in an ordinary conversation are just text", sum(1 for e in plain.events if e.get("kind") == "note") == n_notes)
del ce.stop
ce.meta.pop("errand")                          # розмову відв'язали між рішенням «це доручення» і збиранням команди
avD = ce.argv(); confD = json.loads(pathlib.Path(avD[avD.index("--mcp-config") + 1]).read_text(encoding="utf-8"))["mcpServers"]
check("a process marked as an errand is launched as one even if the conversation was detached meanwhile", "--strict-mcp-config" in avD
      and "--errand" in pathlib.Path(avD[avD.index("--settings") + 1]).read_text(encoding="utf-8") and confD["mozok"]["env"]["MOZOK_CHAT"] == ce.meta["id"])
ce.meta["errand"] = "e1"; ce.errand_run = False
pv = plain.argv(); pconf = json.loads(pathlib.Path(pv[pv.index("--mcp-config") + 1]).read_text(encoding="utf-8"))["mcpServers"]
check("an ordinary conversation is launched as before", "--strict-mcp-config" not in pv and set(pconf) == {"mozok_ask"})
out = ce.ask("Write", {"file_path": str(edir / "other" / "a.txt"), "content": "x"}, "t1")
check("an errand's edit outside its folder is refused at once, without a card for the owner", out["allow"] is False and "лише у своїй теці" in out["message"] and not ce.pending)
check("…by a relative path climbing out, by a missing path and for notebooks too", not ce.ask("Edit", {"file_path": "..\\other\\a.txt"}, "t2")["allow"]
      and not ce.ask("Write", {"content": "x"}, "t3")["allow"] and not ce.ask("NotebookEdit", {"notebook_path": str(edir / "other" / "n.ipynb")}, "t4")["allow"] and not ce.pending)
import threading as _th
got = {}
th = _th.Thread(target=lambda: got.update(ce.ask("Write", {"file_path": "notes\\a.txt", "content": "x"}, "t5")), daemon=True); th.start()
check("inside its folder the errand asks the owner as usual", settle(lambda: len(ce.pending) == 1))
th.join(3)
check("…and without an answer it is a refusal, not a silent pass", got.get("allow") is False)
th = _th.Thread(target=lambda: got.update(plain.ask("Write", {"file_path": str(edir / "other" / "a.txt"), "content": "x"}, "t6")), daemon=True); th.start()
check("an ordinary conversation may ask about any folder", settle(lambda: len(plain.pending) == 1)); th.join(3)
check("inside(): the folder itself and its children, nothing else", ch.inside(".", str(edir / "work")) and ch.inside("a\\b.txt", str(edir / "work"))
      and not ch.inside(str(edir / "work2" / "a.txt"), str(edir / "work")) and not ch.inside("D:\\elsewhere\\a.txt" if _os.name == "nt" else "/elsewhere", str(edir / "work")))
try:
    from starlette.testclient import TestClient as _TC
    from aihome_cc.adapters import http_api as _api
    from aihome_cc import agent_gateway as _gw
    seen = []
    class Gate:
        def call(self, tool, args, actor, errand=False): seen.append((tool, actor, errand)); return {"status": "ok", "result": {}}
    fe = types.SimpleNamespace(chats=regE, gateway=Gate(), journal=types.SimpleNamespace(add=lambda *a, **k: None), web=None, agents=None)
    _gw.TOKEN_FILE = edir / "agent_token"          # не чіпати ключ справжнього встановлення
    tokf = _gw.load_agent_token()
    appE = _TC(_api.build_app(fe, "T" * 40), base_url="http://127.0.0.1:8787")
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "mozok_jobs_list", "arguments": {}}}
    H0 = {"Authorization": "Bearer " + tokf, "X-Mozok-Client": "Claude%20Code"}
    appE.post("/api/agent/mcp", json=call, headers={**H0, "X-Mozok-Chat": ce.meta["id"], "X-Mozok-Chat-Key": ce.key})
    appE.post("/api/agent/mcp", json=call, headers={**H0, "X-Mozok-Chat": plain.meta["id"], "X-Mozok-Chat-Key": plain.key})
    bad = [appE.post("/api/agent/mcp", json=call, headers={**H0, **h}).status_code for h in (
        {"X-Mozok-Chat": ce.meta["id"], "X-Mozok-Chat-Key": "wrong"}, {"X-Mozok-Chat": ce.meta["id"]}, {"X-Mozok-Chat-Key": ce.key},
        {"X-Mozok-Chat": "no-such-chat", "X-Mozok-Chat-Key": ce.key})]
    appE.post("/api/agent/mcp", json=call, headers=H0)
    check("the core tells an errand's call from the others by the conversation key", seen == [("jobs_list", "mcp:Доручення", True), ("jobs_list", "mcp:Claude Code", False),
          ("jobs_list", "mcp:Claude Code", False)])
    check("a call that names a conversation but cannot prove it is refused, not treated as an ordinary agent", bad == [401] * 4)
    # власник написав у розмову посеред ходу: позначку знято, але запущений процес лишається дорученням
    ce.errand_run, ce.alive = True, lambda: True
    ce.meta.pop("errand", None)
    del seen[:]
    appE.post("/api/agent/mcp", json=call, headers={**H0, "X-Mozok-Chat": ce.meta["id"], "X-Mozok-Chat-Key": ce.key})
    r7 = ce.ask("MultiEdit", {"file_path": str(edir / "other" / "a.txt"), "edits": []}, "t7")
    check("a process started as an errand keeps the errand's limits after the conversation is detached", seen == [("jobs_list", "mcp:Доручення", True)] and r7["allow"] is False)
    check("a refused edit leaves a note in the feed", any(e.get("kind") == "note" and "поза своєю текою" in e.get("text", "") for e in ce.events))
    ce.stop()
    check("once that process is gone the conversation is an ordinary one, and its key no longer opens anything", not ce.is_errand() and ce.key == ""
          and appE.post("/api/agent/mcp", json=call, headers={**H0, "X-Mozok-Chat": ce.meta["id"], "X-Mozok-Chat-Key": "k" * 24}).status_code == 401)
    ce.meta["errand"] = "e1"
except ImportError:
    print("starlette is not installed: route checks skipped")

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)

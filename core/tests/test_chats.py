"""AH-174: розмови з агентом — розбір потоку CLI, дозволи, відновлення. Без справжнього Claude Code."""
import sys, json, pathlib, tempfile, threading, time, queue, logging
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import chats as ch, snapshot

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

log = logging.getLogger("t")
tmp = pathlib.Path(tempfile.mkdtemp())

class Pipe:
    def __init__(self): self.q = queue.Queue(); self.closed = False
    def __iter__(self): return self
    def __next__(self):
        x = self.q.get()
        if x is None: raise StopIteration
        return x
    def put(self, o): self.q.put(json.dumps(o) + "\n" if not isinstance(o, str) else o)
    def end(self): self.q.put(None)

class Proc:
    def __init__(self, argv, cwd):
        self.argv, self.cwd, self.stdout, self.stderr, self.sent, self.code = argv, cwd, Pipe(), Pipe(), [], None
        self.stdin = self
    def write(self, s): self.sent.append(json.loads(s))
    def flush(self): pass
    def poll(self): return self.code
    def wait(self): 
        while self.code is None: time.sleep(0.01)
        return self.code
    def kill(self): self.code = -9; self.stdout.end(); self.stderr.end()
    def exit(self, code=0): self.code = code; self.stdout.end(); self.stderr.end()

procs = []
def spawn(argv, cwd):
    p = Proc(argv, cwd); procs.append(p); return p
def settle(cond, t=2.0):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.01)
    return cond()

reg = ch.ChatRegistry(log, state=tmp, exe=lambda: "claude.exe", spawn=spawn, ask_wait=0.4, reaper=False)
check("brief cuts long strings and deep lists", ch.brief({"a": "x" * 700, "b": list(range(40))})["a"].endswith("(+100)") and len(ch.brief({"b": list(range(40))})["b"]) == 25 and ch.brief(list(range(40)))[-1] == "… (+16)" and ch.brief({str(k): k for k in range(30)})["…"] == "+6" and len(ch.brief(list(range(24)))) == 24)
check("result_text joins blocks", ch.result_text([{"type": "text", "text": "a"}, {"type": "image"}, {"type": "text", "text": "b"}]) == "a\n[image]\nb")
try: reg.create(cwd=str(tmp / "nope")); check("missing folder refused", False)
except ch.ChatError: check("missing folder refused", True)
try: reg.create(cwd=str(tmp), mode="bogus"); check("unknown mode refused", False)
except ch.AgentError: check("unknown mode refused", True)
c = reg.create(title="Перша", cwd=str(tmp), model="opus")
cid = c.meta["id"]
check("created with defaults", c.meta["model"] == "opus" and c.meta["mode"] == "manual" and not c.meta["started"] and len(cid) == 36)
check("no process before the first message", not c.alive() and procs == [])
try: c.send("  ", "ui"); check("empty message refused", False)
except ch.ChatError: check("empty message refused", True)

c.send("привіт", "ui")
p = procs[-1]
check("first start uses --session-id and stream flags", ["--session-id", cid] == p.argv[p.argv.index("--session-id"):][:2] and "--resume" not in p.argv
      and all(x in p.argv for x in ("-p", "stream-json", "--include-partial-messages", "--permission-prompt-tool", "mcp__mozok_ask__ask")))
check("model and mode passed", p.argv[p.argv.index("--model") + 1] == "opus" and p.argv[p.argv.index("--permission-mode") + 1] == "manual")
check("user message written to stdin", p.sent == [{"type": "user", "message": {"role": "user", "content": "привіт"}}] and c.busy)
cfg = json.loads((tmp / "agent_chats" / f"{cid}.mcp.json").read_text(encoding="utf-8"))["mcpServers"]["mozok_ask"]
check("permission bridge config carries chat id and one-time key", cfg["env"]["MOZOK_CHAT"] == cid and cfg["env"]["MOZOK_CHAT_KEY"] == c.key and len(c.key) > 20)
check("key lookup", reg.by_key(cid, c.key) is c and reg.by_key(cid, "x") is None and reg.by_key(cid, "") is None)

p.stdout.put({"type": "system", "subtype": "init", "model": "claude-opus-5-6", "permissionMode": "default", "slash_commands": ["b", "a"], "mcp_servers": [{"name": "aihome", "status": "connected"}]})
p.stdout.put("not json\n")
p.stdout.put({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "При"}}})
p.stdout.put({"type": "stream_event", "parent_tool_use_id": "t9", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "SUB"}}})
check("partial text streams, subagent deltas ignored", settle(lambda: c.partial == "При"))
check("init marks the session started", c.meta["started"] and c.info["commands"] == ["a", "b"] and c.info["model"] == "claude-opus-5-6")
p.stdout.put({"type": "assistant", "message": {"content": [{"type": "text", "text": "Привіт!"}, {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls " + "x" * 900}}],
                                               "usage": {"input_tokens": 10, "cache_read_input_tokens": 500, "cache_creation_input_tokens": 90}}})
check("text and tool events", settle(lambda: [e["kind"] for e in c.events] == ["user", "text", "tool"]) and c.partial == "" and c.events[2]["input"]["command"].endswith("(+303)"))
check("context tokens from usage", settle(lambda: c.info.get("context_tokens") == 600))

got = {}
th = threading.Thread(target=lambda: got.update(c.ask("Bash", {"command": "ls"}, "t1"))); th.start()
check("permission request becomes an event", settle(lambda: c.events[-1]["kind"] == "ask") and c.public()["waiting"] == 1)
req = c.events[-1]["req"]
c.answer(req, True, "", "ui"); th.join(2)
check("owner's allow reaches the bridge", got == {"allow": True, "message": ""} and c.events[-1] == {**c.events[-1], "kind": "answer", "allow": True, "by": "ui"})
try: c.answer(req, True, "", "ui"); check("answered request cannot be answered twice", False)
except ch.ChatError: check("answered request cannot be answered twice", True)
got2 = {}
th = threading.Thread(target=lambda: got2.update(c.ask("Write", {"file_path": "x"}, "t2"))); th.start(); th.join(3)
check("no answer in time means deny", got2["allow"] is False and c.events[-1]["kind"] == "answer" and c.events[-1]["by"] == "mozok" and c.public()["waiting"] == 0)

p.stdout.put({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": False, "content": [{"type": "text", "text": "y" * 5000}]}]}})
p.stdout.put({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "resetsAt": 123}})
p.stdout.put({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 1200, "num_turns": 2, "usage": {"output_tokens": 42}, "total_cost_usd": 0.01,
              "modelUsage": {"claude-opus-5-6": {"contextWindow": 200000}}})
check("tool result capped, turn result closes the turn", settle(lambda: c.events[-1]["kind"] == "result") and not c.busy
      and c.events[-2]["more"] == 1000 and len(c.events[-2]["text"]) == 4000 and c.events[-1]["out_tokens"] == 42)
check("limits and context window kept", reg.rate_limit == {"status": "allowed", "resetsAt": 123} and c.info["context_window"] == 200000 and c.meta["last"])
# ---- стиснення розмови (AH-227) ----
check("the fill at the end of a turn is kept with the conversation", c.meta.get("context_tokens") == c.info.get("context_tokens") and c.meta.get("context_tokens", 0) > 0)
check("the context size survives a core restart: it is kept with the conversation", c.meta["context_window"] == 200000 and ch.Chat(reg, dict(c.meta)).info.get("context_window") == 200000
      and all("context_window" not in ch.Chat(reg, {**c.meta, "context_window": bad}).info for bad in ("big", True, -200000, 0, 10 ** 12, 1.5)))
check("...and so does the last fill, so the ring is there right after a restart", ch.Chat(reg, {**c.meta, "context_tokens": 50000}).info.get("context_tokens") == 50000
      and all("context_tokens" not in ch.Chat(reg, {**c.meta, "context_tokens": bad}).info for bad in (True, -1, "x", 10 ** 12)))
c.handle({"type": "system", "subtype": "status", "status": "compacting"})
check("a 'compacting' status outside a turn sets no phase", not c.phase)
c.info["context_tokens"] = 190000; c.meta["context_tokens"] = 190000; c.busy = True
c.handle({"type": "system", "subtype": "status", "status": "compacting"})
check("while the CLI compacts, the conversation says so", c.phase.get("what") == "compacting")
c.partial = ""
c.handle({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "summary the CLI writes for itself"}}})
check("text streamed while compacting is not shown as the agent's answer", c.partial == "" and c.phase.get("what") == "compacting")
c.owed = [(77, True)]; n_ev = len(c.events)
c.handle({"type": "user", "isReplay": True, "isSynthetic": True, "message": {"role": "user", "content": "summary"}})
check("a synthetic replayed message takes nobody's queued message", c.owed == [(77, True)] and len(c.events) == n_ev)
c.owed = []
c.handle({"type": "system", "subtype": "compact_boundary", "compact_metadata": {"trigger": "auto", "pre_tokens": 190000}})
check("the boundary itself ends the compacting phase", c.phase.get("what") == "waiting" and "context_tokens" not in c.meta and "context_tokens" not in c.view()["info"])
ev_c = c.events[-1]
check("compaction leaves a mark in the feed with how much there was; the old fill figure is dropped until the next answer",
      ev_c["kind"] == "compact" and ev_c["tokens"] == 190000 and "manual" not in ev_c and "context_tokens" not in c.info and c.info["context_window"] == 200000)
c.handle({"type": "system", "subtype": "compact_boundary", "compact_metadata": {"trigger": "manual", "pre_tokens": "many"}})
c.handle({"type": "system", "subtype": "compact_boundary"})
c.handle({"type": "system", "subtype": "status", "status": "compacting"}); c.handle({"type": "system", "subtype": "status", "status": None})
check("a compaction that ends without a boundary (status: null) ends the phase as well", c.phase.get("what") == "waiting")
check("a manual one is marked as such; odd or missing figures are simply left out", c.events[-2].get("manual") is True and "tokens" not in c.events[-2] and c.events[-1]["kind"] == "compact" and "tokens" not in c.events[-1])
c.handle({"type": "system", "subtype": "compact_boundary", "compact_metadata": {"trigger": "auto", "pre_tokens": -5}})
c.handle({"type": "system", "subtype": "compact_boundary", "compact_metadata": {"trigger": "auto", "pre_tokens": True}})
check("negative or boolean figures are left out too", "tokens" not in c.events[-1] and "tokens" not in c.events[-2])
c.handle({"type": "system", "subtype": "compact_boundary", "compact_metadata": "odd"})
c.handle({"type": "system", "subtype": "status", "status": "requesting"})
check("after it the phase goes back to waiting for the model", c.phase.get("what") == "waiting")
c.busy = False; c.phase = {}

v = c.view(after=2)
check("view returns events after seq", [e["seq"] for e in v["events"]][0] == 3 and v["chat"]["title"] == "Перша" and v["pending"] == [])
t0 = time.time(); w = c.wait(c.seq, c.rev, 0.3)
check("long poll waits when nothing changes", time.time() - t0 >= 0.25 and w["events"] == [])
threading.Timer(0.1, lambda: c.emit("note", text="x")).start(); t0 = time.time(); w = c.wait(c.seq, c.rev, 3)
check("long poll wakes on a new event", time.time() - t0 < 1.5 and [e["kind"] for e in w["events"]] == ["note"])

# вкладення
import base64
b64 = lambda raw: base64.b64encode(raw).decode()
c.send("глянь", "ui", [{"name": "..\\..\\shot?.png", "type": "image/png", "data": b64(b"PNGDATA")}, {"name": "notes.txt", "type": "text/plain", "data": b64(b"hello")}])
sent = p.sent[-1]["message"]["content"]; ev = c.events[-1]
check("image goes inline, other file by path", [x["type"] for x in sent] == ["text", "image"] and sent[1]["source"] == {"type": "base64", "media_type": "image/png", "data": b64(b"PNGDATA")}
      and "notes.txt" in sent[0]["text"] and sent[0]["text"].startswith("глянь"))
check("files saved inside the chat folder with safe names", [f["name"] for f in ev["files"]] == ["shot.png", "notes.txt"] and all(pathlib.Path(f["path"]).parent == tmp / "agent_chat_files" / cid for f in ev["files"])
      and pathlib.Path(ev["files"][1]["path"]).read_bytes() == b"hello" and ev["files"][0]["image"] and not ev["files"][1]["image"])
c.busy = False
c.send("", "ui", [{"name": "a.png", "type": "image/png", "data": b64(b"X")}])
check("files without text allowed", [x["type"] for x in p.sent[-1]["message"]["content"]] == ["image"])
c.busy = False
for bad, why in (([{"name": "a", "data": "@@@"}], "bad base64"), ([{"name": "a", "data": ""}], "empty"), ([{"name": "a", "data": b64(b"x")}] * 11, "too many"), (["x"], "not a dict")):
    try: c.send("x", "ui", bad); check("attachment refused: " + why, False)
    except ch.ChatError: check("attachment refused: " + why, True)
n_user = sum(1 for e in c.events if e["kind"] == "user")
check("refused attachment leaves no message", n_user == 3)

# AH-176: мініатюри, стеля вкладень
fdir = tmp / "agent_chat_files" / cid
n_files = len(list(fdir.iterdir()))
try: c.send("x", "ui", [{"name": "ok.png", "type": "image/png", "data": b64(b"A")}, {"name": "bad", "data": "@@@"}]); check("bad file in a batch refuses the batch", False)
except ch.ChatError: check("bad file in a batch refuses the batch", True)
check("refused batch leaves no files on disk", len(list(fdir.iterdir())) == n_files)
check("file event names the stored file and marks thumbnails", ev["files"][0]["file"] == pathlib.Path(ev["files"][0]["path"]).name and ev["files"][0]["thumb"] and not ev["files"][1]["thumb"])
check("attachment lookup by name", c.file_path(ev["files"][0]["file"]).read_bytes() == b"PNGDATA")
(tmp / "agent_chat_files" / "secret.txt").write_text("s")
for bad in ("", "..", "../secret.txt", "..\\secret.txt", "C:\\x", "nope.png", "a/b.png", str(tmp / "agent_chat_files" / "secret.txt")):
    try: c.file_path(bad); check("attachment lookup refuses " + repr(bad), False)
    except ch.ChatError: check("attachment lookup refuses " + repr(bad), True)
old_cap = ch.MAX_CHAT_BYTES; ch.MAX_CHAT_BYTES = c.files_bytes() + 3
try: c.send("x", "ui", [{"name": "big.bin", "data": b64(b"12345")}]); check("attachment cap per chat", False)
except ch.ChatError as e: check("attachment cap per chat", "стеля" in str(e) and len(list(fdir.iterdir())) == n_files)
c.busy = False
c.send("x", "ui", [{"name": "s.bin", "data": b64(b"123")}]); c.busy = False
check("attachment within the cap accepted", c.public()["files_bytes"] == ch.MAX_CHAT_BYTES and len(list(fdir.iterdir())) == n_files + 1)
ch.MAX_CHAT_BYTES = old_cap
n_user += 1

# AH-176: «завжди дозволяти» для інструмента в межах розмови
gotA = {}
th = threading.Thread(target=lambda: gotA.update(c.ask("Write", {"file_path": "a"}, "t20"))); th.start()
settle(lambda: c.public()["waiting"] == 1)
check("allow without always makes no rule", c.answer(c.events[-1]["req"], True, "", "ui") is None and c.public()["allow"] == []); th.join(2)
th = threading.Thread(target=lambda: gotA.update(c.ask("Write", {"file_path": "a"}, "t21"))); th.start()
settle(lambda: c.public()["waiting"] == 1)
check("deny with always makes no rule", c.answer(c.events[-1]["req"], False, "", "ui", True) is None and c.public()["allow"] == []); th.join(2)
th = threading.Thread(target=lambda: gotA.update(c.ask("Write", {"file_path": "a"}, "t22"))); th.start()
settle(lambda: c.public()["waiting"] == 1)
check("allow always returns the tool and stores the rule", c.answer(c.events[-1]["req"], True, "", "ui", True) == "Write" and c.public()["allow"] == ["Write"] and c.events[-1].get("always") is True); th.join(2)
n_ev = len(c.events); t0 = time.time()
r = c.ask("Write", {"file_path": "b"}, "t23")
check("ruled tool allowed at once with an event, no card", r == {"allow": True, "message": ""} and time.time() - t0 < 0.3 and len(c.events) == n_ev + 1
      and c.events[-1]["kind"] == "auto" and c.events[-1]["tool_id"] == "t23" and c.public()["waiting"] == 0)
th = threading.Thread(target=lambda: gotA.update(x=c.ask("Bash", {"command": "ls"}, "t24"))); th.start()
check("other tools still ask", settle(lambda: c.public()["waiting"] == 1)); c.answer(c.events[-1]["req"], False, "", "ui"); th.join(2)
check("rule survives a restart", ch.ChatRegistry(log, state=tmp, exe=lambda: "claude.exe", spawn=spawn, reaper=False).get(cid).public()["allow"] == ["Write"])
check("forget removes the rule", c.forget("Write") is True and c.forget("Write") is False and c.public()["allow"] == [])
th = threading.Thread(target=lambda: gotA.update(y=c.ask("Write", {}, "t25"))); th.start()
check("after forget the tool asks again", settle(lambda: c.public()["waiting"] == 1)); c.answer(c.events[-1]["req"], True, "", "ui"); th.join(2)

# AH-176: ліміти — лише відомі поля
check("limit info keeps known plain fields only", ch.limit_info({"status": "allowed", "resetsAt": 5, "rateLimitType": "five_hour", "credential_expires_at": 9, "token": "x", "nested": {"a": 1}})
      == {"status": "allowed", "resetsAt": 5, "rateLimitType": "five_hour"} and ch.limit_info("x") is None and ch.limit_info({"token": "x"}) is None)
reg.limits_fn = lambda: {"items": [{"id": "five_hour", "used": 12}], "updated": 1}
check("describe carries subscription limits", reg.describe()["limits"]["items"][0]["used"] == 12 and reg.describe()["max_chat_bytes"] == ch.MAX_CHAT_BYTES)
def boom(): raise RuntimeError("x")
reg.limits_fn = boom
check("broken limits source is not fatal", reg.describe()["limits"] is None)

# AH-176: маршрути — мініатюра вкладення, правило через відповідь, зняття правила
try:
    from starlette.testclient import TestClient
    from aihome_cc.adapters import http_api
    class J:
        def __init__(self): self.rows = []
        def add(self, *a): self.rows.append(a)
    class F: pass
    f = F(); f.chats = reg; f.journal = J(); f.web = None; f.agents = None
    app = TestClient(http_api.build_app(f, "T" * 40), base_url="http://127.0.0.1:8787")
    H = {"Authorization": "Bearer " + "T" * 40}
    name = ev["files"][0]["file"]
    r = app.get(f"/api/v1/chats/{cid}/files/{name}", headers=H)
    check("route serves the image attachment", r.status_code == 200 and r.content == b"PNGDATA" and r.headers["content-type"] == "image/png")
    check("route needs the token", app.get(f"/api/v1/chats/{cid}/files/{name}").status_code == 401)
    check("route refuses non-images", app.get(f"/api/v1/chats/{cid}/files/{ev['files'][1]['file']}", headers=H).status_code == 415)
    check("route refuses traversal and unknown names", app.get(f"/api/v1/chats/{cid}/files/..%5Csecret.txt", headers=H).status_code == 404
          and app.get(f"/api/v1/chats/{cid}/files/nope.png", headers=H).status_code == 404
          and app.get(f"/api/v1/chats/00000000-0000-0000-0000-000000000000/files/{name}", headers=H).status_code == 404)
    th = threading.Thread(target=lambda: c.ask("Read", {"file_path": "a"}, "t30")); th.start()
    settle(lambda: c.public()["waiting"] == 1)
    r = app.post(f"/api/v1/chats/{cid}", headers=H, json={"answer": {"req": c.events[-1]["req"], "allow": True, "always": True}}); th.join(2)
    check("answer with always over the API stores the rule and journals it", r.status_code == 200 and r.json()["chat"]["allow"] == ["Read"] and f.journal.rows[-1][1] == "chats.rule")
    r = app.post(f"/api/v1/chats/{cid}", headers=H, json={"forget": "Read"})
    check("forget over the API removes the rule", r.status_code == 200 and r.json()["chat"]["allow"] == [] and len(f.journal.rows) == 2)
    th = threading.Thread(target=lambda: c.ask("Read", {"file_path": "a"}, "t31")); th.start()
    settle(lambda: c.public()["waiting"] == 1)
    r = app.post(f"/api/v1/chats/{cid}", headers=H, json={"answer": {"req": [e for e in c.events if e["kind"] == "ask"][-1]["req"], "allow": True, "minutes": 60}}); th.join(2)
    check("answer with minutes over the API stores a temporary rule and journals it", r.status_code == 200 and r.json()["chat"]["allow"] == []
          and list(r.json()["chat"]["allow_until"]) == ["Read"] and "60 хв" in f.journal.rows[-1][3])
    app.post(f"/api/v1/chats/{cid}", headers=H, json={"forget": "Read"})
    n_rows = len(f.journal.rows)
    for extra in ({"minutes": "60"}, {"minutes": 99999}, {"minutes": 1.5}):
        th = threading.Thread(target=lambda: c.ask("Read", {"file_path": "a"}, "t32")); th.start()
        settle(lambda: c.public()["waiting"] == 1)
        r = app.post(f"/api/v1/chats/{cid}", headers=H, json={"answer": {"req": [e for e in c.events if e["kind"] == "ask"][-1]["req"], "allow": True, **extra}}); th.join(2)
    check("bad minutes over the API are a plain allow: no rule, no journal row", r.status_code == 200 and r.json()["chat"]["allow_until"] == {} and r.json()["chat"]["allow"] == [] and len(f.journal.rows) == n_rows)
except ImportError as e:
    print("SKIP http routes:", e)

# зміна налаштувань перезапускає процес із --resume
try:
    c.busy = True; reg.set_options(cid, model="sonnet"); check("options refused mid-turn", False)
except ch.ChatError: check("options refused mid-turn", True)
c.busy = False
c.busy = True
check("rename allowed mid-turn", reg.set_options(cid, title="Проміжна") == ["title"])
c.busy = False
check("rename alone keeps the process", reg.set_options(cid, title="Нова назва") == ["title"] and c.alive())
check("model change stops the process", reg.set_options(cid, model="sonnet", mode="plan") == ["model", "mode"] and not c.alive() and p.code == -9)
c.send("далі", "web:phone")
p2 = procs[-1]
check("next message resumes the same session", p2 is not p and p2.argv[p2.argv.index("--resume") + 1] == cid and "--session-id" not in p2.argv
      and p2.argv[p2.argv.index("--model") + 1] == "sonnet" and c.events[-1]["by"] == "web:phone")

# процес упав посеред ходу
p2.stderr.put("boom happened\n"); time.sleep(0.05); p2.exit(1)
check("crash mid-turn reported, chat usable again", settle(lambda: c.events[-1]["kind"] == "error" and not c.busy and not c.alive()) and "код 1" in c.events[-1]["text"])

# перервати хід: дозвіл, що чекав, стає відмовою
c.send("ще", "ui"); p3 = procs[-1]; got3 = {}
th = threading.Thread(target=lambda: got3.update(c.ask("Bash", {"command": "rm"}, "t5"))); th.start()
settle(lambda: c.public()["waiting"] == 1)
c.stop("Хід перервано власником."); th.join(2)
check("interrupt kills the process and denies what was waiting", p3.code == -9 and got3.get("allow") is False and not c.busy and c.events[-1] == {**c.events[-1], "kind": "note"})

# перезапуск ядра: розмови й події на місці, завислий запит позначено
settle(lambda: not any(t.name == f"chat-{cid[:8]}" for t in threading.enumerate()))      # читач убитого процесу ще може дописати подію
c.emit("ask", req="zz", tool_id="t7", name="Bash", input={})
reg2 = ch.ChatRegistry(log, state=tmp, exe=lambda: "claude.exe", spawn=spawn, reaper=False)
c2 = reg2.get(cid)
check("chats and events survive a restart", c2.meta["title"] == "Нова назва" and c2.meta["started"] and len(c2.events) == len(c.events) and c2.seq == c.seq)
check("unanswered request from the previous run marked stale", c2.events[-1].get("stale") is True and not any(e.get("stale") for e in c2.events[:-1]))
d = reg2.describe()
check("describe lists chats and options", len(d["chats"]) == 1 and d["models"] and d["available"] and d["chats"][0]["alive"] is False)

for i in range(ch.MAX_CHATS - 1): reg2.create(cwd=str(tmp))
try: reg2.create(cwd=str(tmp)); check("chat limit", False)
except ch.ChatError: check("chat limit", True)
check("close removes the chat, its event file and attachments", reg2.close(cid) == "Нова назва" and cid not in reg2.chats and not (tmp / "agent_chats" / f"{cid}.jsonl").exists() and not (tmp / "agent_chat_files" / cid).exists())
try: reg2.get(cid); check("closed chat is gone", False)
except ch.ChatError: check("closed chat is gone", True)

# хід наживо: що агент робить зараз, роздуми, повідомлення посеред ходу
clock = [1000.0]
reg3 = ch.ChatRegistry(log, state=tmp / "live", exe=lambda: "claude.exe", spawn=spawn, reaper=False, now=lambda: clock[0])
q = reg3.create(cwd=str(tmp)); q.send("зроби", "ui"); pq = procs[-1]
user = lambda text, **kw: {"type": "user", "message": {"role": "user", "content": text}, **kw}
check("CLI asked to confirm the messages it takes", "--replay-user-messages" in pq.argv)
v = q.view()
check("a turn starts in the waiting phase", v["phase"]["what"] == "waiting" and v["turn_since"] == 1000.0 and v["now"] == 1000.0 and "queued" not in q.events[-1])
pq.stdout.put(user("зроби", isReplay=True))
pq.stdout.put({"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "thinking", "thinking": ""}}})
check("thinking phase", settle(lambda: q.phase.get("what") == "thinking"))
clock[0] = 1008.0
pq.stdout.put({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "", "estimated_tokens": 150}}})
pq.stdout.put({"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "", "signature": "x"}]}})
check("thought recorded with its duration and no text", settle(lambda: q.events[-1]["kind"] == "thought") and q.events[-1]["ms"] == 8000 and q.events[-1]["tokens"] == 150 and "text" not in q.events[-1]
      and not any(e["kind"] == "taken" for e in q.events))
pq.stdout.put({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "q1", "name": "Bash", "input": {"command": "sleep 8"}}]}})
check("tool phase names the tool", settle(lambda: q.phase.get("what") == "tool") and q.phase["name"] == "Bash" and q.phase["since"] == 1008.0)
q.send("ще одне", "ui"); mid = q.events[-1]
check("a message during the turn is accepted and marked queued", mid["queued"] is True and pq.sent[-1]["message"]["content"] == "ще одне" and q.busy and q.phase["what"] == "tool")
pq.stdout.put({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "q1", "content": "ok"}]}})
pq.stdout.put(user("ще одне", isReplay=True))
check("taken once the CLI confirms it", settle(lambda: q.events[-1]["kind"] == "taken") and q.events[-1]["of"] == mid["seq"] and q.owed == [] and q.phase["what"] == "waiting")
pq.stdout.put({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Го"}}})
check("writing phase", settle(lambda: q.phase.get("what") == "writing"))
q.send("запізніле", "ui"); late = q.events[-1]["seq"]
pq.stdout.put({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 9000, "num_turns": 2, "usage": {}})
check("a message not yet taken keeps the chat busy after the turn ends", settle(lambda: q.events[-1]["kind"] == "result") and q.busy and q.view()["phase"] == {})
pq.stdout.put(user("запізніле", isReplay=True))
pq.stdout.put({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 500, "num_turns": 1, "usage": {}})
check("the next turn takes it and frees the chat", settle(lambda: not q.busy) and [e["of"] for e in q.events if e["kind"] == "taken"] == [mid["seq"], late] and q.view()["turn_since"] == 0)
q.send("довге", "ui"); pq.stdout.put(user("довге", isReplay=True)); settle(lambda: q.owed == [])
q.send("не встигло", "ui"); lost = q.events[-1]["seq"]
q.stop("Хід перервано власником.")
check("interrupt says which queued messages the agent never saw", [e["kind"] for e in q.events[-2:]] == ["note", "dropped"] and q.events[-1]["of"] == [lost] and q.owed == [] and not q.busy)
q.send("знову", "ui"); pq2 = procs[-1]
pq2.stdout.put({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5, "num_turns": 1, "usage": {}})
check("a CLI that confirms nothing still ends the turn", settle(lambda: not q.busy) and q.owed == [])

# м'яке переривання: CLI лишається живим
z = reg3.create(cwd=str(tmp)); z.send("довго", "ui"); pz = procs[-1]
pz.stdout.put(user("довго", isReplay=True)); settle(lambda: z.owed == [])
gz = {}
th = threading.Thread(target=lambda: gz.update(z.ask("Bash", {"command": "x"}, "z1"))); th.start(); settle(lambda: z.public()["waiting"] == 1)
z.send("на потім", "ui"); kept = z.events[-1]["seq"]
z.interrupt("Хід перервано власником.", grace=0.5); th.join(2)
check("soft interrupt asks the CLI to stop and keeps the process", pz.sent[-1]["request"] == {"subtype": "interrupt"} and pz.sent[-1]["type"] == "control_request" and pz.code is None
      and z.busy and z.view()["phase"]["what"] == "stopping" and gz.get("allow") is False)
pz.stdout.put({"type": "control_response", "response": {"subtype": "success"}})
pz.stdout.put({"type": "result", "subtype": "error_during_execution", "is_error": True, "duration_ms": 700, "num_turns": 1, "usage": {}, "result": "x"})
check("the stopped turn is not shown as an error; the queued message stays owed", settle(lambda: z.events[-1]["kind"] == "result") and z.events[-1]["stopped"] is True and z.events[-1]["ok"]
      and "text" not in z.events[-1] and z.busy and [o[0] for o in z.owed] == [kept] and z.halting is None)
time.sleep(0.7)
check("no kill after the CLI obeyed", pz.code is None and z.alive())
pz.stdout.put(user("на потім", isReplay=True))
pz.stdout.put({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5, "num_turns": 1, "usage": {}})
check("the kept message is taken by the next turn in the same process", settle(lambda: not z.busy) and z.events[-2]["kind"] == "taken" and procs[-1] is pz)
z.send("глухий", "ui"); pz.stdout.put(user("глухий", isReplay=True)); settle(lambda: z.owed == [])
z.interrupt("Хід перервано власником.", grace=0.3)
check("a CLI that does not obey is stopped after the grace period", settle(lambda: pz.code == -9, 2) and not z.busy and z.events[-1]["kind"] == "note")
z.send("двічі", "ui"); pz2 = procs[-1]
z.interrupt("Хід перервано власником.", grace=30); z.interrupt("Хід перервано власником.", grace=30)
check("pressing stop twice kills at once", pz2.code == -9 and not z.busy)
z.interrupt("x")
check("interrupt of an idle chat is harmless", not z.busy and not z.alive())

# ---- AH-209: вхідна скринька ----
reg9 = ch.ChatRegistry(log, state=pathlib.Path(tempfile.mkdtemp()), exe=lambda: "claude.exe", spawn=spawn, ask_wait=5, reaper=False)
n = reg9.create(title="Скринька", cwd=str(tmp)); nid = n.meta["id"]
check("a new chat has nothing for the owner", reg9.inbox() == [] and n.public()["unread"] is False)
n.send("зроби", "ui"); pn = procs[-1]
pn.stdout.put({"type": "assistant", "message": {"content": [{"type": "text", "text": "Готово, зробив."}]}})
check("a running turn is not unread yet", settle(lambda: n.events[-1]["kind"] == "text") and reg9.inbox() == [])
got = {}
th = threading.Thread(target=lambda: got.update(n.ask("Bash", {"command": "dir"}, "t1")), daemon=True); th.start()
check("a permission request is in the inbox with its tool and input", settle(lambda: len(reg9.inbox()) == 1)
      and reg9.inbox()[0]["kind"] == "ask" and reg9.inbox()[0]["tool"] == "Bash" and reg9.inbox()[0]["input"] == {"command": "dir"}
      and reg9.inbox()[0]["chat"] == nid and reg9.inbox()[0]["title"] == "Скринька")
n.answer(reg9.inbox()[0]["req"], True, "", "ui"); th.join(2)
check("an answered request leaves the inbox", got.get("allow") is True and reg9.inbox() == [])
for lines, cut in ((60, False), (150, True)):      # the card over the window offers "Allow" only when it shows the whole edit
    body = "".join(f"line number {k}\n" for k in range(lines)) + "LAST\n"; (tmp / "card.txt").unlink(missing_ok=True)
    th = threading.Thread(target=lambda: n.ask("Write", {"file_path": str(tmp / "card.txt"), "content": body}, f"w{lines}"), daemon=True); th.start(); settle(lambda: len(reg9.inbox()) == 1); row = reg9.inbox()[0]
    check(f"a new file of {lines} lines: the card {'is marked as cut' if cut else 'is complete'}", bool(row.get("cut")) is cut and ("LAST" in json.dumps(row.get("diff"))) is not cut)
    n.answer(row["req"], False, "", "ui"); th.join(2)
pn.stdout.put({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5, "num_turns": 1, "usage": {}})
check("a finished turn nobody saw is unread, with the agent's last words", settle(lambda: len(reg9.inbox()) == 1)
      and reg9.inbox()[0]["kind"] == "done" and reg9.inbox()[0]["text"] == "Готово, зробив." and n.public()["unread"] is True)
last = n.events[-1]["seq"]
check("seeing an older event keeps it unread", n.mark_seen(last - 1) and len(reg9.inbox()) == 1)
check("seeing the result clears it, and is remembered", n.mark_seen(last + 50) and reg9.inbox() == [] and n.meta["seen"] == last
      and json.loads(reg9.file.read_text(encoding="utf-8"))[0]["seen"] == last and not n.mark_seen(1))
n.send("ще", "ui")
pn.stdout.put({"type": "result", "subtype": "error_max_turns", "is_error": True, "duration_ms": 5, "num_turns": 9, "usage": {}, "result": "Забагато кроків"})
check("a failed turn is listed as failed with its reason", settle(lambda: len(reg9.inbox()) == 1) and reg9.inbox()[0]["kind"] == "failed" and reg9.inbox()[0]["text"] == "Забагато кроків")
n.send("і ще", "ui"); n.interrupt("x", grace=30)
pn.stdout.put({"type": "result", "subtype": "error_during_execution", "is_error": True, "duration_ms": 5, "num_turns": 1, "usage": {}})
check("a turn the owner stopped is not news", settle(lambda: not n.busy) and reg9.inbox() == [])
import shutil      # власна копія: reg9 ще дописує свої файли у фоні
apart = pathlib.Path(tempfile.mkdtemp()); (apart / reg9.file.name).write_text(reg9._stored(), encoding="utf-8"); shutil.copytree(reg9.dir, apart / reg9.dir.name)
old = ch.ChatRegistry(log, state=apart, exe=lambda: "claude.exe", spawn=spawn, reaper=False)
del old.chats[nid].meta["seen"]; old.save()
old2 = ch.ChatRegistry(log, state=apart, exe=lambda: "claude.exe", spawn=spawn, reaper=False)
check("chats from before the inbox do not show up as unread", old2.inbox() == [] and old2.chats[nid].meta["seen"] == old2.chats[nid].seq)
from aihome_cc import state as st_mod
class F: pass
f9 = F(); f9.chats = reg9
n.send("останнє", "ui"); pn.stdout.put({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5, "num_turns": 1, "usage": {}}); settle(lambda: not n.busy)
box = st_mod.inbox(f9, [{"id": "ha", "items": [{"id": "ha:x", "title": "HA не відповідає", "state": "crit", "detail": "д", "paused": False},
                                             {"id": "ha:y", "title": "t", "state": "warn", "detail": "", "paused": True},
                                             {"id": "ha:z", "title": "t", "state": "ok", "detail": "", "paused": False}]}],
                   [{"id": "ap1", "created": 5.0, "title": "T", "target": "X", "actor": "mcp:a"}])
check("state inbox: approvals first, then chats, then live problems; chat text in untranslated fields",
      [i["kind"] for i in box] == ["approval", "done", "alert"] and box[0]["approval"] == "ap1" and box[1]["name"] == "Скринька"
      and "title" not in box[1] and box[2]["id"] == "alert:ha:x" and box[2]["group"] == "ha")
# ---- AH-224: правка файла — дифом ----
src = tmp / "conf.yaml"; src.write_text("a: 1\nb: 2\nc: 3\n", encoding="utf-8")
n.send("прав", "ui")
pn.stdout.put({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "e1", "name": "Edit", "input": {"file_path": "conf.yaml", "old_string": "b: 2", "new_string": "b: 20"}},
                                                             {"type": "tool_use", "id": "e2", "name": "Bash", "input": {"command": "ls"}}]}})
check("an Edit tool event carries a diff with line numbers from the chat folder; other tools do not",
      settle(lambda: n.events[-1].get("tool_id") == "e2") and n.events[-2]["diff"]["lines"] == ["@@ -2 +2 @@", "-b: 2", "+b: 20"] and "diff" not in n.events[-1])
gd = {}
big = "\n".join(f"k{i}: {i}" for i in range(300))
th = threading.Thread(target=lambda: gd.update(n.ask("Write", {"file_path": str(tmp / "fresh.yaml"), "content": big}, "e3")), daemon=True); th.start()
check("a permission request for a Write shows the new file as a diff; the inbox copy is shorter but counts the rest",
      settle(lambda: n.public()["waiting"] == 1) and n.events[-1]["diff"]["new"] is True and len(n.events[-1]["diff"]["lines"]) == 200 and n.events[-1]["diff"]["more"] == 100
      and len(reg9.inbox()[0]["diff"]["lines"]) == 80 and reg9.inbox()[0]["diff"]["more"] == 220 and reg9.inbox()[0]["diff"]["added"] == 300)
n.answer(reg9.inbox()[0]["req"], False, "", "ui"); th.join(2)
pn.stdout.put({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5, "num_turns": 1, "usage": {}}); settle(lambda: not n.busy)
n.mark_seen(n.seq)

# ---- AH-222: питання агента з варіантами ----
Q = {"questions": [{"question": "Який фрукт?", "header": "Фрукт", "multiSelect": False, "options": [{"label": "Яблуко", "description": "a"}, {"label": "Манго", "description": "m"}]},
                   {"question": "Які дні?", "header": "Дні", "multiSelect": True, "options": [{"label": "Пн"}, {"label": "Вт"}]}]}
n.meta["allow"] = ["AskUserQuestion"]                      # правило «завжди дозволяти» на питання не діє
gq = {}
th = threading.Thread(target=lambda: gq.update(n.ask("AskUserQuestion", Q, "q1")), daemon=True); th.start()
check("a question waits for the owner even with an allow rule, and is marked as a question",
      settle(lambda: n.public()["waiting"] == 1) and n.events[-1]["kind"] == "ask" and n.events[-1]["question"] is True
      and n.events[-1]["input"]["questions"][0]["options"][1]["label"] == "Манго" and reg9.inbox()[0]["question"] is True)
rq = reg9.inbox()[0]["req"]
def bad(fn):
    try: fn(); return False
    except ch.ChatError: return True
check("a partial or malformed answer is refused and the question stays", bad(lambda: n.answer(rq, True, "", "ui", False, {"Який фрукт?": "Манго"}))
      and bad(lambda: n.answer(rq, True, "", "ui", False, "x")) and n.public()["waiting"] == 1)
n.answer(rq, True, "", "ui", True, {"Який фрукт?": "Манго", "Які дні?": ["Пн", "Вт"], "зайве": "x"}); th.join(2)
check("answers go back as tool input: one string per question, lists joined, extras dropped",
      gq == {"allow": True, "message": "", "input": {**Q, "answers": {"Який фрукт?": "Манго", "Які дні?": "Пн, Вт"}}}
      and n.events[-1]["kind"] == "answer" and n.events[-1]["answers"]["Які дні?"] == "Пн, Вт" and "always" not in n.events[-1])
gq2 = {}
th = threading.Thread(target=lambda: gq2.update(n.ask("AskUserQuestion", Q, "q2")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
n.answer(reg9.inbox()[0]["req"], False, "", "ui"); th.join(2)
check("skipping a question tells the agent so, without input", gq2["allow"] is False and "пропустив" in gq2["message"] and "input" not in gq2)
gq4 = {}
mixed = {"questions": [{"question": "без варіантів"}, {"question": "Колір?", "options": [{"label": "Синій"}]}]}
th = threading.Thread(target=lambda: gq4.update(n.ask("AskUserQuestion", mixed, "q4")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
n.answer(reg9.inbox()[0]["req"], True, "", "ui", False, {"0": "Синій"}); th.join(2)
check("answers are numbered over the questions the window can show", gq4["input"]["answers"] == {"Колір?": "Синій"})
gq3 = {}
th = threading.Thread(target=lambda: gq3.update(n.ask("AskUserQuestion", {"nope": 1}, "q3")), daemon=True); th.start(); th.join(2)
check("a malformed AskUserQuestion falls back to the ordinary rule path", gq3 == {"allow": True, "message": ""})
n.meta["allow"] = []
# AH-223: план агента — окреме рішення власника; правила його не покривають, згода знімає режим плану
PLAN = {"plan": "# План\n\n1. Прочитати конфіг\n2. Змінити <b>одну</b> автоматизацію", "planFilePath": "C:/x/.claude/plans/p.md"}
n.meta["mode"] = "plan"; n.meta["allow"] = ["ExitPlanMode"]; n.meta["allow_until"] = {"ExitPlanMode": reg9.now() + 600}
gp = {}
th = threading.Thread(target=lambda: gp.update(n.ask("ExitPlanMode", PLAN, "p1")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
ask_ev = [e for e in n.events if e["kind"] == "ask"][-1]; item = [i for i in reg9.inbox() if i["kind"] == "ask"][-1]
check("a plan is never covered by an always or a timed rule: the owner is asked", not gp and ask_ev.get("plan") is True and ask_ev["plan_text"] == PLAN["plan"])
check("the inbox shows that a plan waits, with its beginning", item.get("plan") is True and item["text"].startswith("# План") and not item.get("question"))
check("a plan cannot be turned into a rule", n.answer(item["req"], False, "  спершу зроби копію  ", "ui", True, None, 60) is None)
th.join(2)
check("sent back: the agent gets the remarks and the chat stays in plan mode", gp["allow"] is False and "спершу зроби копію" in gp["message"] and "доопрацювати" in gp["message"]
      and n.meta["mode"] == "plan" and n.meta["allow"] == ["ExitPlanMode"])
gp2 = {}
th = threading.Thread(target=lambda: gp2.update(n.ask("ExitPlanMode", PLAN, "p2")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
rule = n.answer(reg9.inbox()[-1]["req"] if reg9.inbox()[-1]["kind"] == "ask" else [i for i in reg9.inbox() if i["kind"] == "ask"][-1]["req"], True, "", "ui", True, None, 60); th.join(2)
saved = [m for m in json.loads(reg9.file.read_text(encoding="utf-8")) if m["id"] == n.meta["id"]][0]
check("approved: the agent goes on, the chat leaves plan mode for good and no rule appears", gp2 == {"allow": True, "message": ""} and rule is None
      and n.meta["mode"] == "manual" and saved["mode"] == "manual" and n.meta["allow"] == ["ExitPlanMode"])
gp3 = {}
th = threading.Thread(target=lambda: gp3.update(n.ask("ExitPlanMode", {"plan": "x" * (ch.MAX_PLAN + 5)}, "p3")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
big = [e for e in n.events if e["kind"] == "ask"][-1]
check("a huge plan is cut in the feed and says so", len(big["plan_text"]) == ch.MAX_PLAN and big.get("plan_cut") is True)
n.answer(big["req"], False, "", "ui"); th.join(2)
gp4 = {}
th = threading.Thread(target=lambda: gp4.update(n.ask("ExitPlanMode", {"nope": 1}, "p4")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
odd = [e for e in n.events if e["kind"] == "ask"][-1]
check("a plan request without text still asks the owner", odd.get("plan") is True and odd["plan_text"] == "" and not gp4)
n.answer(odd["req"], False, "", "ui"); th.join(2)
n.meta["allow"] = []; n.meta["allow_until"] = {}
def plan_ask(tid, tool_event=None):
    out = {}
    if tool_event: n.emit("tool", tool_id=tid, name="ExitPlanMode", input={}, **tool_event)
    th = threading.Thread(target=lambda: out.update(n.ask("ExitPlanMode", PLAN, tid)), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
    return out, th, [e for e in n.events if e["kind"] == "ask"][-1]["req"]
for flags in ((True, None), (False, 60)):
    n.meta["mode"] = "plan"; out, th, req = plan_ask("p5")
    got_rule = n.answer(req, True, "", "ui", flags[0], None, flags[1]); th.join(2)
    ans = [e for e in n.events if e["kind"] == "answer"][-1]
    check(f"approving a plan with always={flags[0]} minutes={flags[1]} creates no rule at all", got_rule is None and out["allow"] is True
          and n.meta["allow"] == [] and not n.meta.get("allow_until") and "always" not in ans and "until" not in ans)
check("the stored request does not repeat the plan text in its input", "plan" not in ([e for e in n.events if e["kind"] == "ask"][-1].get("input") or {}))
for mode in ("acceptEdits", "auto", "manual"):
    n.meta["mode"] = mode; out, th, req = plan_ask("p6"); n.answer(req, True, "", "ui"); th.join(2)
    check(f"a plan approved in a chat that is in mode {mode} leaves the mode alone", n.meta["mode"] == mode)
n.meta["mode"] = "plan"; out, th, req = plan_ask("p7", {"parent": "task1"}); n.answer(req, True, "", "ui"); th.join(2)
check("a sub-agent's plan does not take the chat itself out of plan mode", out["allow"] is True and n.meta["mode"] == "plan")
out, th, req = plan_ask("p8"); n.answer(req, True, "", "ui"); th.join(2)
try: n.answer(req, True, "", "ui"); twice = False
except ch.ChatError: twice = True
a = n.argv()
check("every start of the CLI carries the settings file with the key guard", a.count("--settings") == 1
      and "agent_guard.py" in pathlib.Path(a[a.index("--settings") + 1]).read_text(encoding="utf-8"))
check("after approval the next start of the CLI is not in plan mode, and a second answer is refused", "plan" not in n.argv() and n.meta["mode"] == "manual" and twice)
n.meta["mode"] = "plan"; out, th, req = plan_ask("p9"); n.stop(); th.join(2)
check("stopping the chat while a plan waits is a refusal and the chat stays in plan mode", out["allow"] is False and n.meta["mode"] == "plan")
out, th, req = plan_ask("p10"); n.answer(req, False, "з" * 5000, "ui"); th.join(2)
check("remarks are capped", len(out["message"]) < 2300)
long_plan = {"plan": "п" * 300}
th = threading.Thread(target=lambda: n.ask("ExitPlanMode", long_plan, "p11"), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
it = [i for i in st_mod.inbox(type("F", (), {"chats": reg9})(), [], []) if i.get("plan")][-1]
check("the inbox row carries the plan's beginning as body, with an ellipsis only when cut", it["body"] == "п" * 240 + "…" and it["name"] == n.meta["title"] and "text" not in it)
n.answer(it["req"], False, "", "ui"); th.join(2)
n.meta["mode"] = "manual"
import importlib, os as _os
_os.environ.update(MOZOK_CORE="http://127.0.0.1:9", MOZOK_CHAT="x", MOZOK_CHAT_KEY="k")
cp = importlib.import_module("aihome_cc.chat_perm")
class R:
    def __init__(self, o): self.o = o
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return json.dumps(self.o).encode()
real = cp.urllib.request.urlopen
cp.urllib.request.urlopen = lambda req, timeout=0: R({"allow": True, "input": {"questions": [], "answers": {"q": "a"}}})
a1 = cp.ask_core({"tool_name": "AskUserQuestion", "input": {"questions": []}})
cp.urllib.request.urlopen = lambda req, timeout=0: R({"allow": True})
a2 = cp.ask_core({"tool_name": "Bash", "input": {"command": "ls"}})
cp.urllib.request.urlopen = real
check("the bridge returns the core's input with answers, and the original input otherwise",
      a1 == {"behavior": "allow", "updatedInput": {"questions": [], "answers": {"q": "a"}}} and a2 == {"behavior": "allow", "updatedInput": {"command": "ls"}})

from aihome_cc import i18n
raw = {"title": "Перезапуск", "nested": {"title": "Завдання"}}
check("tool input in the inbox is never run through the translator", i18n.localize({"inbox": [{"kind": "ask", "input": raw}]}, "en")["inbox"][0]["input"] is raw)

# AH-240: дозвіл на час — інструмент годину не питає, потім питає знову
tclock = [5000.0]
tdir = pathlib.Path(tempfile.mkdtemp())
regT = ch.ChatRegistry(log, state=tdir, exe=lambda: "claude.exe", spawn=spawn, ask_wait=5, reaper=False, now=lambda: tclock[0])
w = regT.create(cwd=str(tmp))
def ask_bg(tool, tid):
    th = threading.Thread(target=lambda: w.ask(tool, {"command": "ls"}, tid)); th.start()
    settle(lambda: w.public()["waiting"] == 1 and any(e["kind"] == "ask" and e.get("tool_id") == tid for e in w.events))
    return th, [e for e in w.events if e["kind"] == "ask"][-1]["req"]
th, rq = ask_bg("Bash", "h1")
check("minutes with allow make a temporary rule", w.answer(rq, True, "", "ui", False, None, 60) == "Bash" and w.public()["allow"] == []
      and w.public()["allow_until"] == {"Bash": 8600} and w.events[-1].get("until") == 8600 and "always" not in w.events[-1]); th.join(2)
n_ev = len(w.events); r = w.ask("Bash", {"command": "ls"}, "h2")
check("temporary rule allows at once and says so", r == {"allow": True, "message": ""} and w.events[-1]["kind"] == "auto" and w.events[-1].get("temp") is True and len(w.events) == n_ev + 1)
check("temporary rule survives a restart", ch.ChatRegistry(log, state=tdir, exe=lambda: "claude.exe", spawn=spawn, reaper=False, now=lambda: tclock[0]).get(w.meta["id"]).public()["allow_until"] == {"Bash": 8600})
tclock[0] = 8601.0
th, rq = ask_bg("Bash", "h3")
check("after the time the agent asks again and the rule is gone", w.public()["allow_until"] == {} and w.public()["waiting"] == 1)
check("bad minutes make no rule", all(ch.rule_minutes(x) is None for x in (0, -5, 1441, 1.5, "60", True, None, float("nan"))) and ch.rule_minutes(60) == 60 and ch.rule_minutes(60.0) == 60
      and w.answer(rq, True, "", "ui", False, None, 99999) is None and w.public()["allow_until"] == {}); th.join(2)
th, rq = ask_bg("Bash", "h4")
check("deny with minutes makes no rule", w.answer(rq, False, "", "ui", False, None, 60) is None and w.public()["allow_until"] == {}); th.join(2)
th, rq = ask_bg("Bash", "h5"); w.answer(rq, True, "", "ui", False, None, 60); th.join(2)
th, rq = ask_bg("Read", "h6"); w.answer(rq, True, "", "ui", False, None, 10); th.join(2)
check("forget removes a temporary rule", w.forget("Read") is True and w.public()["allow_until"] == {"Bash": 12201} and w.forget("Read") is False)
th, rq = ask_bg("Read", "h7")
check("a temporary rule covers only its tool and its chat", w.public()["allow_until"].keys() == {"Bash"} and regT.create(cwd=str(tmp)).public()["allow_until"] == {})
check("always beats minutes and replaces the temporary rule", w.answer(rq, True, "", "ui", True, None, 60) == "Read" and w.public()["allow"] == ["Read"] and "Read" not in w.public()["allow_until"]); th.join(2)
w.meta["allow_until"] = {"Bash": 12201, "Junk": "soon", "Old": 1, "Far": tclock[0] + 10 * 86400, "Flag": True}
check("broken, expired and impossibly long entries are dropped", w.public()["allow_until"] == {"Bash": 12201})
tclock[0] -= 500000
check("a clock set far back does not stretch a temporary rule", w.public()["allow_until"] == {})
tclock[0] += 500000
# дві відповіді на один запит: друга не проходить і правила не лишає
th, rq = ask_bg("Grep", "h9")
w.answer(rq, False, "", "ui")
try: w.answer(rq, True, "", "web:P", False, None, 60); second = "passed"
except ch.ChatError: second = "refused"
th.join(2)
check("a second answer to the same request is refused and leaves no rule", second == "refused" and "Grep" not in w.public()["allow_until"])
th, rq = ask_bg("Grep", "h10")
p10 = w.pending[rq]; p10["claimed"] = True          # відповідь власника вже взяла запит
w._settle(p10, False, "пізно", "mozok")
check("a request taken by the owner's answer is not closed by another path", p10["done"] is False)
w._settle(p10, True, "", "ui", claimed=True); th.join(2)
th, rq = ask_bg("Glob", "h11")
import concurrent.futures as cf
with cf.ThreadPoolExecutor(8) as ex:
    def one(i):
        try: return w.answer(rq, i % 2 == 0, "", "ui", False, None, 60)
        except ch.ChatError: return "refused"
    outs = list(ex.map(one, range(8)))
th.join(2)
last = [e for e in w.events if e["kind"] == "answer"][-1]
check("of many simultaneous answers exactly one wins, and the rule matches what the card says",
      outs.count("refused") == 7 and (("Glob" in w.public()["allow_until"]) == bool(last["allow"])))
w.forget("Glob")
th, rq = ask_bg("Glob", "h12"); w.answer(rq, True, "", "ui", False, None, 60); th.join(2)
th, rq = ask_bg("LS", "h13"); w.answer(rq, True, "", "ui", False, None, 60); th.join(2)
with cf.ThreadPoolExecutor(2) as ex:
    list(ex.map(w.forget, ["Glob", "LS"]))
check("two removals at once both hold", not ({"Glob", "LS"} & w.public()["allow_until"].keys()))
th = threading.Thread(target=lambda: w.ask("AskUserQuestion", {"questions": [{"question": "Так?", "options": [{"label": "Так"}, {"label": "Ні"}]}]}, "h8")); th.start()
settle(lambda: w.public()["waiting"] == 1); rq = [e for e in w.events if e["kind"] == "ask"][-1]["req"]
w.answer(rq, True, "", "ui", False, {"0": "Так"}, 60); th.join(2)
check("a question never becomes a rule", "AskUserQuestion" not in w.public()["allow_until"] and w.public()["allow"] == ["Read"])

# AH-239: бюджет ходу — час, кроки, частка ліміту підписки
bclock = [9000.0]; lim = {"used": 10, "resets": 99999.0, "age": 0}
regB = ch.ChatRegistry(log, state=pathlib.Path(tempfile.mkdtemp()), exe=lambda: "claude.exe", spawn=spawn, reaper=False, now=lambda: bclock[0])
regB.limits_fn = lambda: {"items": [{"id": "five_hour", "used": lim["used"], "resets_at": lim["resets"]}, {"id": "seven_day", "used": 99, "resets_at": 99999.0}], "updated": bclock[0] - lim["age"]}
def bad_budget(raw):
    try: ch.budget_of(raw); return False
    except ch.ChatError: return True
check("budget is normalised and a wrong one is refused, not ignored", ch.budget_of({"minutes": 10, "steps": 0, "limit": None, "x": 5}) == {"minutes": 10}
      and ch.budget_of(None) == {} and ch.budget_of({}) == {} and ch.budget_of({"steps": 40.0, "limit": 80}) == {"steps": 40, "limit": 80}
      and all(bad_budget(x) for x in ({"minutes": -1}, {"minutes": 1441}, {"steps": 1.5}, {"limit": 101}, {"limit": "80"}, {"steps": True}, {"minutes": float("nan")}, {"minutes": float("inf")}, {"steps": 1e999}, [1], "x")))
tool_use = lambda i: {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"s{i}", "name": "Read", "input": {}}]}}
fin = lambda: {"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5}
g1 = regB.create(cwd=str(tmp), budget={"steps": 2})
check("a chat can be created with a budget and shows it", g1.public()["budget"] == {"steps": 2} and regB.describe()["budget_max"]["limit"] == 100)
g1.send("працюй", "ui"); pg = procs[-1]
pg.stdout.put(tool_use(1)); pg.stdout.put(tool_use(2))
settle(lambda: g1.steps == 2)
check("within the step budget nothing happens", g1.over is None and not any(m.get("type") == "control_request" for m in pg.sent))
pg.stdout.put(tool_use(3))
check("the step over the budget softly interrupts the turn", settle(lambda: g1.over == {"kind": "steps", "n": 2}) and pg.sent[-1]["request"] == {"subtype": "interrupt"} and pg.code is None)
pg.stdout.put(fin())
check("the summary names the budget and the counters reset", settle(lambda: not g1.busy) and g1.events[-1]["kind"] == "result" and g1.events[-1]["budget"] == {"kind": "steps", "n": 2}
      and g1.events[-1]["stopped"] is True and g1.steps == 0 and g1.over is None)
item = [i for i in g1.inbox() if i["kind"] in ("done", "failed")]
check("a budget stop is news in the inbox, unlike the owner's own stop", len(item) == 1 and item[0]["budget"] == {"kind": "steps", "n": 2} and g1.public()["unread"] is True)
g1.send("далі", "ui"); pg.stdout.put(tool_use(4)); settle(lambda: g1.steps == 1)
check("the next turn counts steps from zero", g1.over is None and g1.steps == 1)
pg.stdout.put(fin()); settle(lambda: not g1.busy)
check("a normal end carries no budget mark", "budget" not in g1.events[-1] and "stopped" not in g1.events[-1])
# час
regB.set_options(g1.meta["id"], budget={"minutes": 5})
g1.send("довго", "ui"); bclock[0] += 299
check("before the time is up the turn goes on", g1.check_budget() is None)
bclock[0] += 2
check("when the time is up the turn is stopped", g1.check_budget() == {"kind": "minutes", "n": 5} and g1.check_budget() is None and pg.sent[-1]["request"] == {"subtype": "interrupt"})
pg.stdout.put(fin()); settle(lambda: not g1.busy)
check("idle chat is never stopped by a budget", g1.check_budget() is None and g1.events[-1]["budget"]["kind"] == "minutes")
# частка ліміту підписки
regB.set_options(g1.meta["id"], budget={"limit": 80})
g1.send("ще", "ui")
check("below the subscription share the turn goes on", g1.check_budget() is None and "budget_blind" not in g1.public())
lim["used"] = 95; lim["resets"] = bclock[0] - 1
check("a limit window that has already reset does not count", g1.check_budget() is None and g1.public().get("budget_blind") is True)
lim["resets"] = None
check("a limit without a reset time is not trusted", g1.check_budget() is None)
lim["resets"] = 99999.0; lim["age"] = 3600; lim["used"] = 50
check("old data below the cap: the turn goes on, and the chat warns that the cap may act late", g1.check_budget() is None and g1.public().get("budget_blind") is True)
lim["used"] = 95
check("old data in a window still open is a lower bound: at the cap the turn is stopped; the weekly limit is not looked at",
      g1.check_budget() == {"kind": "limit", "n": 80, "used": 95})
pg.stdout.put(fin()); settle(lambda: not g1.busy)
try: g1.send("знову", "ui"); refused = False
except ch.ChatError as e: refused = "95 %" in str(e) and not g1.busy
check("a new turn is refused while the limit is already over the cap, instead of being started and stopped", refused)
lim["used"] = 10
regB.limits_fn = lambda: (_ for _ in ()).throw(RuntimeError("no file"))
g1.send("і ще", "ui")
check("unknown limits do not stop the turn", g1.check_budget() is None)
pg.stdout.put({"type": "rate_limit_event", "rate_limit_info": {"rateLimitType": "five_hour", "status": "allowed", "resetsAt": bclock[0] + 500}})
settle(lambda: g1.info.get("rate_limit"))
check("a limit report without a share says nothing about usage", g1.check_budget() is None and g1.public().get("budget_blind") is True)
pg.stdout.put({"type": "rate_limit_event", "rate_limit_info": {"rateLimitType": "five_hour", "utilization": 0.91, "resetsAt": bclock[0] + 500}})
settle(lambda: g1.info["rate_limit"].get("utilization"))
check("the chat's own limit report is enough when no terminal session reports", settle(lambda: g1.info.get("rate_limit")) and g1.check_budget() == {"kind": "limit", "n": 80, "used": 91})
pg.stdout.put(fin()); settle(lambda: not g1.busy); g1.info.pop("rate_limit", None)
regB.limits_fn = lambda: {"items": [{"id": "five_hour", "used": lim["used"], "resets_at": lim["resets"]}], "updated": bclock[0] - lim["age"]}
# субагенти, очікування власника, черга, процес, що вийшов сам
regB.set_options(g1.meta["id"], budget={"steps": 2})
g1.send("делегуй", "ui")
sub_use = lambda i: {"type": "assistant", "parent_tool_use_id": "task1", "message": {"content": [{"type": "tool_use", "id": f"u{i}", "name": "Read", "input": {}}]}}
for i in range(3): pg.stdout.put(sub_use(i))
check("sub-agent tool calls count as steps", settle(lambda: g1.over == {"kind": "steps", "n": 2}))
pg.stdout.put(fin()); settle(lambda: not g1.busy)
regB.set_options(g1.meta["id"], budget={"minutes": 5}); regB.ask_wait = 5
g1.send("спитай", "ui")
thb = threading.Thread(target=lambda: g1.ask("Bash", {"command": "ls"}, "b1")); thb.start()
settle(lambda: g1.public()["waiting"] == 1); bclock[0] += 3000
check("time spent waiting for the owner does not use up the budget", g1.check_budget() is None and g1.public()["waiting"] == 1)
g1.answer([e for e in g1.events if e["kind"] == "ask"][-1]["req"], True, "", "ui"); thb.join(2)
bclock[0] += 200
check("after the answer the clock goes on from where it stood", g1.check_budget() is None and g1.waited >= 3000)
bclock[0] += 200
check("and the budget still stops the turn when its own time is used", g1.check_budget() == {"kind": "minutes", "n": 5})
g1.replays = True; g1.owed = []                 # CLI підтверджує взяті повідомлення
g1.send("з черги", "ui")                       # повідомлення в черзі: після зупиненого ходу піде наступний
pg.stdout.put(fin()); settle(lambda: g1.events[-1]["kind"] == "result")
check("the next queued turn starts clean and is not marked as stopped", g1.busy and g1.over is None and g1.halting is None and g1.waited == 0)
pg.stdout.put({"type": "user", "isReplay": True, "message": {"role": "user", "content": "з черги"}}); pg.stdout.put(fin()); settle(lambda: not g1.busy)
news = [i for i in g1.inbox() if i["kind"] in ("done", "failed")]
check("the budget stop stays the news even after the queued turn finished normally", len(news) == 1 and news[0].get("budget") == {"kind": "minutes", "n": 5} and "stopped" not in g1.events[-1])
turn_before = g1.turn
g1.send("старе рішення", "ui"); g1.over = None
g1.interrupt("x", turn=turn_before)
check("a stop decided for a turn that is gone does not touch the next one", g1.busy and g1.halting is None and pg.code is None)
pg.stdout.put(fin()); settle(lambda: not g1.busy)
regB.set_options(g1.meta["id"], budget={"steps": 1})
g1.send("вийде сам", "ui"); pg.stdout.put(tool_use(21)); pg.stdout.put(tool_use(22))
settle(lambda: g1.over is not None); pg.exit(0)
check("a CLI that exits after the budget interrupt leaves a budget summary, not a crash report", settle(lambda: not g1.busy and not g1.alive() and g1.events[-1]["kind"] == "result")
      and g1.events[-1]["kind"] == "result" and g1.events[-1]["budget"] == {"kind": "steps", "n": 1} and g1.halting is None and g1.over is None)
g1.send("новий процес", "ui"); pg = procs[-1]; pg.stdout.put(tool_use(23)); pg.stdout.put(tool_use(24))
check("the budget works again in the next process", settle(lambda: g1.over == {"kind": "steps", "n": 1}))
g1.interrupt("Хід перервано власником.")
check("the owner's second stop kills the process and still reports the budget", pg.code == -9 and [e for e in g1.events if e["kind"] == "result"][-1].get("budget") == {"kind": "steps", "n": 1} and not g1.busy)
regB.set_options(g1.meta["id"], budget={"steps": 1})
g1.send("не слухає", "ui"); pg = procs[-1]; pg.stdout.put(tool_use(25)); pg.stdout.put(tool_use(26))
settle(lambda: g1.over is not None)
check("a CLI that ignores the interrupt is stopped after the grace time, with the budget summary", settle(lambda: pg.code == -9, 9) and [e for e in g1.events if e["kind"] == "result"][-1].get("budget") == {"kind": "steps", "n": 1})
g1.send("хід", "ui"); pg = procs[-1]; pg.stdout.put(fin()); settle(lambda: not g1.busy)
regB.set_options(g1.meta["id"], budget={})
# бюджет, заданий посеред ходу, діє одразу; зняття бюджету
g1.send("хід", "ui"); pg.stdout.put(tool_use(7)); pg.stdout.put(tool_use(8)); settle(lambda: g1.steps == 2)
check("a budget set during a turn applies at once and does not restart the process", regB.set_options(g1.meta["id"], budget={"steps": 1}) == ["budget"]
      and g1.over == {"kind": "steps", "n": 1} and pg.code is None and g1.alive())
pg.stdout.put(fin()); settle(lambda: not g1.busy)
check("an empty budget removes it and a wrong one changes nothing", regB.set_options(g1.meta["id"], budget={}) == ["budget"] and g1.public()["budget"] == {}
      and bad_budget({"steps": -3}) and regB.set_options(g1.meta["id"], title="Б") == ["title"])
try: regB.set_options(g1.meta["id"], title="Змінена", budget={"steps": "many"}); kept = False
except ch.ChatError: kept = g1.meta["title"] == "Б"
check("a wrong budget refuses the whole change", kept)
# CLI не послухався — процес зупинено, але підсумок про бюджет усе одно є
regB.set_options(g1.meta["id"], budget={"steps": 1})
g1.send("впертий", "ui"); pg2 = procs[-1]; pg = pg2
g1.over = {"kind": "steps", "n": 1}; g1.stop("Хід зупинено за бюджетом розмови.")
check("a hard stop over the budget still leaves a summary for the inbox", [e for e in g1.events if e["kind"] in ("result", "note")][-1].get("budget") == {"kind": "steps", "n": 1} and pg2.code == -9
      and any(i.get("budget") for i in g1.inbox()) and g1.over is None)
check("budget survives a restart", ch.ChatRegistry(log, state=regB.file.parent, exe=lambda: "claude.exe", spawn=spawn, reaper=False).get(g1.meta["id"]).public()["budget"] == {"steps": 1})

# AH-229: знімок стану дому — раз, із першим повідомленням, і власник бачить його у стрічці
regS = ch.ChatRegistry(log, state=pathlib.Path(tempfile.mkdtemp()), exe=lambda: "claude.exe", spawn=spawn, reaper=False)
calls = []
SNAP = "<mozok-snapshot>\nПроблем зараз немає.\n</mozok-snapshot>"
regS.snapshot_fn = lambda: calls.append(1) or SNAP
h1 = regS.create(cwd=str(tmp), snapshot=True)
h1.send("привіт", "ui"); ph = procs[-1]
sent = ph.sent[-1]["message"]["content"]
check("the first message carries the snapshot before the owner's text", sent == SNAP + "\n\nпривіт" and len(calls) == 1)
check("the feed shows exactly what the agent got, and the owner's message stays as typed", [e["kind"] for e in h1.events[-2:]] == ["user", "snapshot"]
      and h1.events[-1]["text"] == SNAP and h1.events[-2]["text"] == "привіт" and h1.meta["snapped"] is True)
ph.stdout.put({"type": "result", "subtype": "success", "is_error": False}); settle(lambda: not h1.busy)
h1.send("ще", "ui")
check("later messages carry no snapshot", ph.sent[-1]["message"]["content"] == "ще" and len(calls) == 1)
again = ch.ChatRegistry(log, state=regS.file.parent, exe=lambda: "claude.exe", spawn=spawn, reaper=False)
again.snapshot_fn = regS.snapshot_fn
again.get(h1.meta["id"]).send("після рестарту", "ui")
check("the snapshot is not sent again after a restart", procs[-1].sent[-1]["message"]["content"] == "після рестарту" and len(calls) == 1)
h2 = regS.create(cwd=str(tmp))
h2.send("без знімка", "ui")
check("a chat created without it gets none", procs[-1].sent[-1]["message"]["content"] == "без знімка" and len(calls) == 1)
empty = []
regS.snapshot_fn = lambda: empty.append(1) or ""
h3 = regS.create(cwd=str(tmp), snapshot=True); h3.send("тихо", "ui"); p3s = procs[-1]
p3s.stdout.put({"type": "result", "subtype": "success", "is_error": False}); settle(lambda: not h3.busy)
h3.send("ще раз", "ui")
check("an empty snapshot adds nothing, leaves no feed entry and is not tried again", p3s.sent[0]["message"]["content"] == "тихо"
      and [e["kind"] for e in h3.events if e["kind"] in ("user", "snapshot")] == ["user", "user"] and len(empty) == 1)
regS.snapshot_fn = lambda: "x" * 99999
h4 = regS.create(cwd=str(tmp), snapshot=True); h4.send("довго", "ui")
check("an oversized snapshot is cut", len(procs[-1].sent[-1]["message"]["content"]) <= snapshot.MAX_CHARS + 10)
# запис не вдався — агент знімка не отримав: стрічка цього не стверджує, а повтор надсилає знімок знову
regS.snapshot_fn = lambda: calls.append(1) or SNAP
h5 = regS.create(cwd=str(tmp), snapshot=True)
n_calls = len(calls); real_spawn = regS.spawn
def broken_spawn(argv, cwd):
    p = Proc(argv, cwd); p.write = lambda s: (_ for _ in ()).throw(OSError("pipe closed")); procs.append(p); return p
regS.spawn = broken_spawn
try: h5.send("перша спроба", "ui"); failed = False
except ch.ChatError: failed = True
check("a failed first write shows no snapshot in the feed and does not mark it as sent", failed and "snapshot" not in [e["kind"] for e in h5.events]
      and not h5.meta.get("snapped") and h5.snapping is False and not h5.busy)
regS.spawn = real_spawn; h5.stop()
h5.send("друга спроба", "ui")
check("the retry carries the snapshot", procs[-1].sent[-1]["message"]["content"] == SNAP + "\n\nдруга спроба" and len(calls) == n_calls + 2 and h5.events[-1]["kind"] == "snapshot")
# зображення в першому повідомленні: знімок іде текстовим блоком перед ними
h6 = regS.create(cwd=str(tmp), snapshot=True)
h6.send("", "ui", [{"name": "p.png", "type": "image/png", "data": b64(b"X")}])
c6 = procs[-1].sent[-1]["message"]["content"]
check("with an image and no text the snapshot is the text block before the image", isinstance(c6, list) and c6[0] == {"type": "text", "text": SNAP} and c6[1]["type"] == "image")
# два одночасні перші повідомлення: знімок збирається й надсилається один раз
slow = []; gate = threading.Event()
regS.snapshot_fn = lambda: (slow.append(1), gate.wait(3), SNAP)[2]
h7 = regS.create(cwd=str(tmp), snapshot=True)
t1 = threading.Thread(target=lambda: h7.send("один", "ui")); t1.start(); settle(lambda: len(slow) == 1)
h7.send("два", "ui"); gate.set(); t1.join(3)
both = [m["message"]["content"] for m in procs[-1].sent if m.get("type") == "user"]
check("two first messages at once: the snapshot is built once and sent once", len(slow) == 1 and sorted(x.startswith(SNAP) for x in both) == [False, True])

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

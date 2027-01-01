"""AH-174: розмови з агентом — розбір потоку CLI, дозволи, відновлення. Без справжнього Claude Code."""
import sys, json, pathlib, tempfile, threading, time, logging
import _env  # noqa: F401 — ізольована тека даних
from _claude_cli import procs, spawn, settle
from aihome_cc import chats as ch

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

log = logging.getLogger("t")
tmp = pathlib.Path(tempfile.mkdtemp())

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

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)

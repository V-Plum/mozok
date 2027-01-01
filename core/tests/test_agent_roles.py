"""Ролі агентів (AH-235): кожен рубіж окремо — шлюз, список MCP, хук, файл налаштувань, місток дозволів, доручення."""
import json, logging, pathlib, subprocess, sys, tempfile, threading, time, types
import _env  # noqa: F401
from aihome_cc import agent_guard as g, agent_gateway as gw, agent_roles as ro, agents, chats as ch, errands as er, errand_form as ef, errand_allow as ea, mcp_http as mh, paths

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
READ = {k for k, v in gw.TOOLS.items() if v.get("read")}

# ---- що має роль ----
names = lambda role: {t["name"].removeprefix("mozok_") for t in mh.tool_list(role)}      # noqa: E731
check("without a role nothing changes", names("") == set(gw.TOOLS) | {"approval_wait"})
check("the watcher sees every reading tool and no other", names("watcher") == READ)
check("the network role: the network, its guide, its requests", names("network") == {k for k in gw.TOOLS if k.startswith("net_")} | {"guide", "dry_run", "approval_status", "approval_wait"})
check("the voice role: only what is listed, no words of other conversations, nothing to wait with", names("voice") == ro.VOICE_TOOLS and ro.VOICE_TOOLS <= set(gw.TOOLS)
      and not names("voice") & {"state", "journal", "agents_list", "agent_send", "board_list", "job_log", "ha_template", "camera_look", "window_look", "approval_wait"})
check("…and no commands or files at all", all(ro.cli_refusal("voice", t) for t in (*ro._EDIT, *ro._REACH, *ro._READ, "AskUserQuestion", "SomethingNew")) and ro.tools_arg("voice") == ["--tools", "ToolSearch", "--setting-sources=", "--disable-slash-commands"]
      and set(ro.permissions("voice")) == {"deny"} and set(ro._EDIT + ro._REACH) <= set(ro.permissions("voice")["deny"]) and not ro.reads_files("voice"))
cfg = json.loads(pathlib.Path(agents.guard_settings(pathlib.Path(tempfile.mkdtemp()), chat="v", role="voice")).read_text(encoding="utf-8"))
check("…without the memory and git state of the house", cfg["autoMemoryEnabled"] is False and cfg["includeGitInstructions"] is False and cfg["hooks"]["PreToolUse"])
check("…given by Mozok itself, not offered in the lists", [r["id"] for r in ro.describe() if r.get("hidden")] == ["voice", "assistant"])
check("the maker sees everything", names("maker") == names(""))
check("an unknown role sees nothing and may do nothing", names("nope") == set() and all(ro.tool_refusal("nope", k, True) for k in gw.TOOLS) and ro.cli_refusal("nope", "Read") and ro.asks_always("nope"))
check("the role text goes into a command line: plain ASCII, one line, no shell signs", all(r["prompt"].isascii() and not set(r["prompt"]) & set("\"&|^%!<>`\r\n") for r in ro.ROLES.values()))
check("the watcher's tools of the CLI only read", not (ro.ROLES["watcher"]["cli"] & (g.WRITERS | {"Bash", "PowerShell", "WebFetch", "WebSearch", "Agent", "Task", "Monitor"})))

# ---- шлюз ----
ran = []
class Acts:
    def risk(self, aid, params=None): return "confirm"
class Rules:
    def has(self, key, errand=False): return True
    def temporary(self, key): return False
fac = types.SimpleNamespace(journal=types.SimpleNamespace(add=lambda *a, **k: None), config=types.SimpleNamespace(get=lambda k, d=None: d), telegram=None)
G = gw.AgentGateway(fac, logging.getLogger("t"), approvals=gw.Approvals(pathlib.Path(tempfile.mkdtemp()) / "a.json"), rules=Rules())
G._plan = lambda tool, args: (args, "confirm", "Т", "Ц", "с")
G._perform = lambda tool, clean, *a, **k: ran.append(tool) or "зроблено"
G._read = lambda tool, args, actor="": {"read": tool}
G._rule = lambda tool, clean, title, target: {"key": tool, "title": title, "target": target}
G._effects = lambda *a: []
def no(fn, *a, part="Роль", **k):
    try: fn(*a, **k); return False
    except gw.GatewayError as e: return part in str(e)
check("a standing permission works for an ordinary agent", G.call("job_run", {"id": "a"}, "x")["status"] == "ok" and ran == ["job_run"]); ran.clear()
check("…but lets the watcher and the network role do nothing", no(G.call, "job_run", {"id": "a"}, "x", role="watcher") and no(G.call, "job_run", {"id": "a"}, "x", role="network") and no(G.call, "notifications_mute", {"minutes": None}, "x", role="watcher") and not ran)
G._plan = lambda tool, args: (args, "safe", "Т", "Ц", "с")
check("a safe action of the maker is asked about too; of others — not", G.call("job_run", {"id": "s"}, "x", role="maker")["status"] == "approval_required" and not ran and G.call("dry_run", {"tool": "job_run", "args": {"id": "s"}}, "x", role="maker")["result"]["would"] == "ask" and G.call("job_run", {"id": "s"}, "x")["status"] == "ok")
ran.clear(); G.approvals._items.clear(); G._plan = lambda tool, args: (args, "confirm", "Т", "Ц", "с"); has = Rules.has; Rules.has = lambda *a, **k: False
one, two = G.call("job_run", {"id": "b"}, "x"), G.call("job_run", {"id": "b"}, "x", role="maker")
check("the maker's request does not borrow another one's “always”", one["approval_id"] != two["approval_id"] and G.approvals.get(two["approval_id"])["rule"] is None and G.call("job_run", {"id": "b"}, "x")["approval_id"] == one["approval_id"])
Rules.has = has; G.approvals._items.clear()
v = G.call("ha_call", {}, "x", role="voice"); check("the voice role asks every time, a standing permission does not help and cannot be given", v["status"] == "approval_required" and not ran and G.approvals.get(v["approval_id"])["rule"] is None
      and no(G.call, "journal", {}, "x", role="voice") and no(G.call, "restart", {}, "x", role="voice") and no(G.call, "dry_run", {"tool": "restart", "args": {}}, "x", role="voice"))
G._plan = lambda tool, args: (args, "safe", "Т", "Ц", "с"); check("…about a safe action too", G.call("notifications_mute", {}, "x", role="voice")["status"] == "approval_required" and not ran)
G._plan = lambda tool, args: (args, "confirm", "Т", "Ц", "с"); G.approvals._items.clear()
r = G.call("job_run", {"id": "a"}, "x", role="maker")
check("the maker is asked about every time, and no standing permission can be given", r["status"] == "approval_required" and not ran and G.approvals.pending()[0].get("rule") is None)
check("the network role reads the network, not the home", G.call("net_overview", {}, "x", role="network")["status"] == "ok" and no(G.call, "ha_states", {}, "x", role="network") and no(G.call, "state", {}, "x", role="network") and no(G.call, "journal", {}, "x", role="network"))
check("…and two topics of the guide", G.call("guide", {"topic": "network"}, "x", role="network") and G.call("guide", {}, "x", role="network") and no(G.call, "guide", {"topic": "zigbee"}, "x", role="network"))
check("a dry run does not go round the role", no(G.call, "dry_run", {"tool": "job_run", "args": {"id": "a"}}, "x", role="watcher") and no(G.call, "dry_run", {"tool": "mozok_ha_call", "args": {}}, "x", role="network")
      and G.call("dry_run", {"tool": "job_run", "args": {"id": "a"}}, "x", role="maker")["result"]["would"] == "ask" and G.call("dry_run", {"tool": "job_run", "args": {"id": "a"}}, "x")["result"]["would"] == "run")
check("an unknown role is refused even reading", no(G.call, "state", {}, "x", role="zzz", part="невідома"))
from aihome_cc.adapters.http_api import _FromChat
listed = mh.handle(_FromChat(G, "c", False, "watcher"), {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, "x")["result"]["tools"]
called = mh.handle(_FromChat(G, "c", False, "watcher"), {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "mozok_job_run", "arguments": {"id": "a"}}}, "x")["result"]
check("over MCP the list is narrowed and a hidden tool is refused", len(listed) == len(READ) and called["isError"] and "Роль" in called["content"][0]["text"] and not ran)

# ---- голос: хто просить і скільки запитів може чекати ----
from aihome_cc import voice_ask as va
G.approvals._items.clear(); vc = types.SimpleNamespace(meta={"title": "Голос: HA"}); FG = _FromChat(G, "v", False, "voice"); who = "mcp:" + va.actor(vc)
G._plan = lambda tool, args: (args, "confirm", "Т", "Ц", "с"); [FG.call("job_run", {"id": f"v{i}"}, who) for i in range(va.PENDING)]
check("the owner sees that a voice asks", "не перевірено" in G.approvals.pending()[0]["actor"])
from aihome_cc import i18n as _i, web_push as _w
seen = _i.localize({"actor": who, "title": "x"}, "en")["actor"]; check("…in English too, on the card and in a notification", seen == "mcp:Voice “HA” (speaker not verified)" and _w.wording({"kind": "approval", "actor": who, "title": "x"}, "en")[0].startswith("Voice “HA” (speaker not verified)") or print(seen))
check("…while a client's own name stays as it is", _i.localize({"actor": "mcp:Голос"}, "en")["actor"] == "mcp:Голос")
check("a renamed conversation does not split the line of the agents' log", ": " not in va.actor(types.SimpleNamespace(meta={"title": "Кухня: стіна"})))
check("voice does not fill the queue of requests: others still can ask", no(FG.call, "job_run", {"id": "more"}, who, part="Нового не створено") and FG.call("jobs_list", {}, who)["status"] == "ok" and G.call("job_run", {"id": "o"}, "x", role="maker")["status"] == "approval_required")
G.approvals._items.clear()

# ---- хук ----
cwd = tempfile.mkdtemp()
def hook(role, tool, inp=None, raw=None, extra=()):
    cmd = [sys.executable, g.__file__, str(paths.STATE), *extra, *(["--role", role] if role is not None else [])]
    p = subprocess.run(cmd, input=raw if raw is not None else json.dumps({"tool_name": tool, "tool_input": inp or {}, "cwd": cwd}).encode(), capture_output=True)
    return p.returncode, "ask" if b'"ask"' in p.stdout else ""
W = {"file_path": str(pathlib.Path(cwd) / "a.txt"), "content": ""}
got = {}
def run(k, *a, **kw): got[k] = hook(*a, **kw)
jobs = {"w read": ("watcher", "Read", {"file_path": W["file_path"]}), "w write": ("watcher", "Write", W), "w bash": ("watcher", "Bash", {"command": "ls"}), "w mcp": ("watcher", "mcp__other__do"), "w new": ("watcher", "SomethingNew"), "w skill": ("watcher", "Skill", {"skill": "deploy"}),
        "w own": ("watcher", "mcp__mozok__mozok_state"), "w ask": ("watcher", "AskUserQuestion"), "n read": ("network", "Read", {"file_path": W["file_path"]}), "n todo": ("network", "TodoWrite"), "m read": ("maker", "Read", {"file_path": W["file_path"]}),
        "m write": ("maker", "Write", W), "m bash": ("maker", "Bash", {"command": "ls"}), "m door": ("maker", "Bash", {"command": "curl http://127.0.0.1:8787/api/v1/state"}), "none": (None, "Write", W), "zzz": ("zzz", "Read", {"file_path": W["file_path"]}), "empty": ("", "Read", {"file_path": W["file_path"]}),
        "m keys": ("maker", "Read", {"file_path": str(paths.STATE / "api_token")})}
ts = [threading.Thread(target=run, args=(k, *a)) for k, a in jobs.items()] + [threading.Thread(target=run, args=("bad", "watcher", ""), kwargs={"raw": b"{"})]
[t.start() for t in ts]; [t.join() for t in ts]
check("hook, watcher: reads; does not write, run, reach foreign servers or tools it does not know", [got["w " + k][0] for k in ("read", "own", "ask", "write", "bash", "mcp", "new", "skill")] == [0, 0, 0, 2, 2, 2, 2, 2] or print(got))
check("hook, network role: not even files", got["n read"][0] == 2 and got["n todo"][0] == 0)
check("hook, maker: reads freely, is asked about writing and commands, does not reach the core by itself", got["m read"] == (0, "") and got["m write"] == (0, "ask") and got["m bash"] == (0, "ask") and got["m door"][0] == 2)
check("hook: Mozok's keys stay closed whatever the role", got["m keys"][0] == 2)
check("hook: no role — as before; an unknown or empty one, or an unreadable call — no", got["none"] == (0, "") and got["zzz"][0] == 2 and got["empty"][0] == 2 and got["bad"][0] == 2)

# ---- файл налаштувань і запуск ----
d = pathlib.Path(tempfile.mkdtemp())
cfg = json.loads(pathlib.Path(agents.guard_settings(d, chat="c1", role="network")).read_text(encoding="utf-8"))
check("settings: the hook knows the role and gets more time; the second line denies", "--role network" in cfg["hooks"]["PreToolUse"][0]["hooks"][0]["command"] and cfg["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"] >= 30 and {"Bash", "Write", "Read", "WebFetch", "Agent"} <= set(cfg["permissions"]["deny"]))
cfg = json.loads(pathlib.Path(agents.guard_settings(d, errand_root=cwd, chat="c2", role="maker")).read_text(encoding="utf-8"))
check("settings: an errand with a role keeps both sets of rules", {"Bash", "Write", "Edit"} <= set(cfg["permissions"]["ask"]) and "--errand" in cfg["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
check("settings: other files cannot switch the hook off", json.loads(pathlib.Path(agents.guard_settings(d, chat="c3")).read_text(encoding="utf-8"))["disableAllHooks"] is False and json.loads(pathlib.Path(agents.status_settings("k", {"disableAllHooks": True}, d)).read_text(encoding="utf-8"))["disableAllHooks"] is False)
class Proc:
    pid = 1
    def __init__(self): self.stdin, self.stdout, self.stderr, self.dead = types.SimpleNamespace(write=lambda b: None, flush=lambda: None, close=lambda: None), iter(()), iter(()), None
    def poll(self): return self.dead
    def terminate(self): self.dead = 0
    kill = terminate
    def wait(self, timeout=None): return 0
reg = ch.ChatRegistry(logging.getLogger("t"), state=pathlib.Path(tempfile.mkdtemp()), exe=lambda: "claude")
def nochat(fn, *a, part="", **k):
    try: fn(*a, **k); return False
    except ch.ChatError as e: return part in str(e)
c = reg.create("Огляд", cwd, role="watcher", snapshot=True); a = c.argv()
check("a chat with a role: only our servers, the role in the prompt, asking mode", "--strict-mcp-config" in a and "--allowedTools=mcp__mozok" in a and a[a.index("--append-system-prompt") + 1] == ro.ROLES["watcher"]["prompt"] and a[a.index("--permission-mode") + 1] == "manual")
srv = json.loads(reg.perm_config(c).read_text(encoding="utf-8"))["mcpServers"]
check("…its bridge names the conversation, so the gateway knows the role", set(srv) == {"mozok_ask", "mozok"} and srv["mozok"]["env"]["MOZOK_CHAT"] == c.meta["id"])
other = [m for m in ch.MODES if m not in ch.ROLE_MODES]
check("a mode that does not ask is refused with a role", other and nochat(reg.create, "x", cwd, mode=other[0], role="maker", part="режим") and nochat(reg.set_options, c.meta["id"], mode=other[0], part="режим"))
check("an unknown role, a role for Codex", nochat(reg.create, "x", cwd, role="boss", part="ролі"))
check("the network role gets no snapshot of the home, the watcher does", "snapshot" not in reg.create("м", cwd, role="network", snapshot=True).meta and c.meta["snapshot"] is True)
check("the window knows the roles and the role of a chat", [r["id"] for r in reg.describe()["roles"]] == list(ro.ROLES) and c.public()["role"] == "watcher")
check("only the role's own tools exist in the CLI", a[a.index("--tools") + 1].split(",") == sorted({*ro.ROLES["watcher"]["cli"], "Skill"}) and "--tools" not in reg.create("м", cwd, role="maker").argv())
reg.set_options(c.meta["id"], mode=""); a = c.argv(); first = c.meta["mode"], a[a.index("--permission-mode") + 1]; c.meta["mode"] = "auto"; a = c.argv()
check("a role always starts in a mode that asks", first == ("manual", "manual") and a[a.index("--permission-mode") + 1] == "manual"); c.meta["mode"] = "manual"
for v in ("", None, [], 0, "gone", ["watcher"], {"a": 1}, True):
    x = reg.create("Зіпсована", cwd, role="watcher"); x.meta.update(role=v, allow=["Bash"], preface="Переказ")
    check(f"a damaged role {v!r} is not the absence of a role", nochat(x.send, "привіт", "ui", part="невідома") and x.meta["preface"] == "Переказ" and x.ask("Bash", {}, "t")["allow"] is False and x.public()["role"] == "?" and nochat(reg.branch, x.meta["id"], 1))
    reg.close(x.meta["id"])
x = reg.create("Зайнято", cwd, role="watcher"); x.meta["preface"] = "Переказ"; keep_gs = reg.guard_settings
def busy(*a, **k): raise PermissionError("зайнято")
reg.guard_settings = busy; check("a busy settings file is explained, and the story of the branch waits", nochat(x.send, "привіт", "ui", part="не записався") and x.meta["preface"] == "Переказ"); reg.guard_settings = keep_gs
n = reg.create("Мережа", cwd, role="network"); two = [{"name": "p.png", "type": "image/png", "data": "AAAA"}, {"name": "a.txt", "type": "text/plain", "data": "AAAA"}]
check("the network role takes no files it cannot read, and none is left on the disk", nochat(n.send, "глянь", "ui", files=two, part="не читає") and n.files_bytes() == 0 and len(n._attach(two[:1])[0]) == 1)
x = reg.create("Ш", cwd, role="network"); x.meta["role"] = "gone"; check("an unknown role is the first reason", nochat(x.send, "глянь", "ui", files=two, part="невідома"))
import os
p = subprocess.run([sys.executable, "-c", "from aihome_cc import mcp_bridge as b; print(len(b.CHAT))"], env=dict(os.environ, MOZOK_CHAT="x", MOZOK_CHAT_KEY=""), capture_output=True, text=True, cwd=pathlib.Path(g.__file__).parents[1])
check("a bridge without the key does not turn into an ordinary agent", p.stdout.strip() == "2" or print(p))
plain = reg.create("Звичайна", cwd); a = plain.argv()
check("an ordinary chat is as it was", "--strict-mcp-config" not in a and "--append-system-prompt" not in a and "role" not in plain.meta)

# ---- місток дозволів ----
check("a request the hook let through is refused by the core too", c.ask("Bash", {"command": "ls"}, "t")["allow"] is False and c.ask("mcp__other__x", {}, "t")["allow"] is False)
m = reg.create("Майстер", cwd, role="maker"); m.meta["allow"] = ["Bash"]; m.meta["allow_until"] = {"Edit": time.time() + 600}
out = []
def asked(tool, **ans):
    th = threading.Thread(target=lambda: out.append(m.ask(tool, {"command": "ls"}, "t"))); th.start()
    for _ in range(200):
        p = [x for x in m.pending.values() if not x["done"]]
        if p: break
        time.sleep(0.01)
    if not p: return None
    kept = m.answer(p[0]["req"], True, "", "ui", **ans); th.join(5)
    return p[0].get("once"), kept
check("the maker is asked although a permission is stored, and none can be given", asked("Bash", always=True) == (True, None) and asked("Edit", minutes=60) == (True, None) and asked("Write", always=True) == (True, None) and out[-1]["allow"] and m.meta["allow"] == ["Bash"])
u = m.emit("user", text="Питання"); m.emit("text", text="Відповідь"); b = reg.branch(m.meta["id"], u["seq"]); check("a branch keeps the role", b.meta["role"] == "maker")

# ---- доручення ----
raw = {"title": "Ніч", "prompt": "Подивись", "daily": "07:00", "cwd": cwd}
E = lambda **k: ef.clean({**raw, **k})      # noqa: E731
def bad(**k):
    try: E(**k); return False
    except ef.ErrandError: return True
check("an errand: the role is kept, an unknown one is refused, none leaves no field", E(role="watcher")["role"] == "watcher" and bad(role="boss") and "role" not in E())
check("a run under another role is another task", ea._task(E(role="watcher")) != ea._task(E()) and ea._task(E()) == ea._task({"prompt": "Подивись", "cwd": cwd}))
e = er.Errands(types.SimpleNamespace(chats=reg, config=fac.config, journal=fac.journal), logging.getLogger("t"), path=pathlib.Path(tempfile.mkdtemp()) / "e.json")
row = e.save(dict(raw, role="maker"), "ui"); e._items[0]["allow"] = ["Bash"]; with_role = e._allow_payload()
check("the seal covers the role", b"maker" in with_role)
again = e.save(dict(raw, id=row["id"], role="watcher"), "ui")
check("changing the role drops the standing permissions; an errand can lose its role", again.get("allow_reset") and "allow" not in e._items[0] and e.describe()["items"][0]["role"] == "watcher" and "role" not in (e.save(dict(raw, id=row["id"], role=""), "ui") and e._items[0]))
e.save(dict(raw, id=row["id"], role="watcher"), "ui"); e.save(dict(raw, id=row["id"], title="Інша назва"), "ui")
check("a window that knows nothing of roles does not take the role away", e._items[0]["role"] == "watcher" and e._items[0]["title"] == "Інша назва")
f = pathlib.Path(tempfile.mkdtemp()) / "e.json"; made = json.loads(e.path.read_text(encoding="utf-8"))[0]
f.write_text(json.dumps([dict(made, id=f"e{k}", role=v, paused=False) for k, v in enumerate(("gone", "", None, ["watcher"]))] + [dict({k: v for k, v in made.items() if k != "role"}, id="fine", paused=False)]), encoding="utf-8")
e2 = er.Errands(e.facade, logging.getLogger("t"), path=f); e2.set_paused("fine", True); left = json.loads(f.read_text(encoding="utf-8"))
check("errands with a role this version does not know stay, unchanged", [r.get("role", "-") for r in left] == ["gone", "", None, ["watcher"], "-"])
check("…say so and do not run", len([x for x in e2.problems() if "виберіть роль" in x["detail"]]) == 4 and [r["role"] for r in e2.describe()["items"]] == ["?"] * 4 + [""])
n = len(reg.chats); ran_ok = []
for r in e2._items[:4]:
    try: e2._run(r, "ui", manual=True)
    except ef.ErrandError as x: ran_ok.append("виберіть роль" in str(x))
check("…even by hand", ran_ok == [True] * 4 and len(reg.chats) == n)
fixed = e2.save(dict(raw, id="e0", role="watcher"), "ui"); check("…until a role is picked", len(e2.problems()) >= 3 and fixed["role"] == "watcher" and not any(x["id"] == "errand:e0" and "виберіть роль" in x["detail"] for x in e2.problems()))
from aihome_cc import profile_check
from aihome_cc import i18n
said = profile_check.summary(profile_check.check({"v": 1, "errands": [{"id": "a", "title": 5, "prompt": "п"}, {"id": "b", "title": "Звіт", "prompt": "зроби", "role": "watcher"}, {"id": "c", "title": "В", "role": None}]}))["errands"]
check("a profile carries the role and names it", said == ["5 → п", "Звіт (роль: Наглядач) → зроби", "В (роль: невідома)"] and i18n.localize({"errands": said}, "en")["errands"][1:] == ["Звіт (role: Watcher) → зроби", "В (role: unknown)"] or print(said))
check("the problem has an English title", i18n.tr("Доручення «B» не запускається", "en") == "Errand “B” does not start")
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

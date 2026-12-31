"""AH-237: розмова з Codex — рукостискання, події ходу, дозволи, черга, зупинка, запобіжник. Без справжнього Codex:
підставний app-server відповідає рядками, вигляд яких знято з живого codex-cli 0.180 (знеособлено)."""
import base64, io, json, logging, os, pathlib, queue, subprocess, sys, tempfile, threading, time
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_guard as G, chat_codex as X, chats as ch, codex_cli as C, codex_guard as CG, difftext, paths

ok = fail = 0
def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond: print("FAIL", name)
def settle(cond, t=4.0):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.01)
    return bool(cond())
def raises(fn, part=""):
    try: fn()
    except (ch.AgentError, ch.ChatError) as e: return part in str(e)
    return False

log = logging.getLogger("t"); log.setLevel(logging.CRITICAL)
tmp = pathlib.Path(tempfile.mkdtemp()); work = tmp / "work"; work.mkdir()

class Pipe:
    def __init__(self): self.q = queue.Queue()
    def __iter__(self): return self
    def __next__(self):
        x = self.q.get()
        if x is None: raise StopIteration
        return x

class Server:
    """Підставний app-server. ways — чим відрізняється від справного."""
    def __init__(self, argv, cwd=None, **ways):
        self.argv, self.cwd, self.ways, self.sent, self.code = argv, cwd, ways, [], None
        self.stdout, self.stderr, self.stdin = Pipe(), Pipe(), self
        self.turns = 0
    def flush(self): pass
    def poll(self): return self.code
    def wait(self):
        while self.code is None: time.sleep(0.005)
        return self.code
    def kill(self):
        if self.code is None: self.code = -9; self.stdout.q.put(None); self.stderr.q.put(None)
    def put(self, o): self.stdout.q.put(json.dumps(o) + "\n")
    def ev(self, method, thread="th1", **p): self.put({"method": method, "params": {"threadId": thread, "turnId": f"tu{self.turns}", **p}})
    def item(self, when, thread="th1", **it): self.ev("item/" + when, thread, item=it)
    def ask(self, rid, method, thread="th1", **p): self.put({"method": method, "id": rid, "params": {"threadId": thread, "turnId": f"tu{self.turns}", **p}})
    def of(self, method): return [m["params"] for m in self.sent if m.get("method") == method]
    def reply(self, rid): return next((m for m in self.sent if m.get("id") == rid and "method" not in m), None)
    def done(self, status="completed", **t): self.ev("turn/completed", turn={"id": f"tu{self.turns}", "status": status, "durationMs": 700, **t})
    def write(self, s):
        if self.code is not None: raise OSError("closed")
        m = json.loads(s); self.sent.append(m); me, i, p, w = m.get("method"), m.get("id"), m.get("params") or {}, self.ways
        if me is None or i is None: return
        if me == w.get("dies"): return self.kill()
        if me in w.get("deaf", ()): return
        say = lambda r: self.put({"id": i, "result": r})
        no = lambda t: self.put({"id": i, "error": {"code": -32600, "message": t}})
        if me == "initialize": say({"userAgent": "codex"})
        elif me == "account/read": say({"account": w.get("account", {"type": "chatgpt", "email": "someone@example.test", "planType": "plus"}), "requiresOpenaiAuth": True})
        elif me == "model/list": say({"data": [{"id": "m-big", "displayName": "Big", "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "ultra"}], "isDefault": True},
                                               {"id": "m-small", "displayName": "Small", "supportedReasoningEfforts": [{"reasoningEffort": "low"}]}, {"id": "m-old", "hidden": True}, {"id": "bad name\n"}]})
        elif me == "account/rateLimits/read": say({"rateLimits": {"primary": {"usedPercent": 12, "windowDurationMins": 300, "resetsAt": time.time() + 900}, "secondary": {"usedPercent": 5, "windowDurationMins": 10080, "resetsAt": time.time() + 9000}}})
        elif me == "hooks/list":
            rows = [{"key": f"k{k}", "currentHash": f"h{k}", "eventName": e, "source": "sessionFlags", "handlerType": "command", "enabled": True, "trustStatus": "untrusted",
                     "command": next(a for a in self.argv if a.startswith(f"hooks.{e[0].upper() + e[1:]}="))} for k, e in enumerate(("preToolUse", "postToolUse"))]
            alien = {**rows[0], "key": "alien", "currentHash": "hx", "source": "user", "command": "codex_guard.py evil"}
            say({"data": [{"cwd": p["cwds"][0], "hooks": w["hooks"](rows) if "hooks" in w else [*rows, alien], "errors": [], "warnings": []}]})
        elif me in ("thread/start", "thread/resume"):
            if w.get("lost") and me == "thread/resume": return no("no rollout found")
            say({"thread": {"id": p.get("threadId") or "th1"}, "model": p.get("model") or "m-big", "modelProvider": w.get("provider", "openai"), "approvalPolicy": p["approvalPolicy"], "approvalsReviewer": w.get("reviewer", p["approvalsReviewer"]),
                 "sandbox": {"type": w.get("box") or {"read-only": "readOnly", "workspace-write": "workspaceWrite"}[p["sandbox"]]}})
        elif me == "turn/start":
            if w.get("no_start"): return no("usage limit reached")
            self.turns += 1; say({"turn": {"id": f"tu{self.turns}"}}); self.ev("turn/started", turn={"id": f"tu{self.turns}"})
            if not w.get("silent"): self.item("completed", type="userMessage", id=f"u{i}", clientId=p.get("clientUserMessageId"), content=[])
        elif me == "turn/steer":
            if w.get("no_steer"): return no("no active turn")
            say({"turnId": p["expectedTurnId"]})
        elif me == "turn/interrupt":
            say({}); self.item("completed", type="agentMessage", id="x", text="ще слово"); self.done("interrupted")

servers = []
ways = {}
def spawn(argv, cwd):
    s = Server(argv, cwd, **ways); servers.append(s); return s

# ---- відомості про Codex ----
cli = C.CodexCli(log, exe=lambda: "codex.exe", spawn=lambda argv: Server(argv), background=False)
check("до першого запиту нічого не вигадано", cli.describe() == {"available": True, "ready": False, "problem": "", "models": [], "efforts": [], "limits": None})
cli.refresh(); d = cli.describe()
check("моделі, зусилля, ліміти", d["ready"] and [m["id"] for m in d["models"]] == ["m-big", "m-small"] and d["efforts"] == ["low", "ultra"] and [(i["id"], i["used"], i["expired"]) for i in d["limits"]["items"]] == [("five_hour", 12, False), ("seven_day", 5, False)])
check("пошти власника у відомостях немає", "example.test" not in json.dumps(d) and "example.test" not in str(cli._state))
cli.saw_limits({"rateLimits": {"primary": {"usedPercent": 30, "windowDurationMins": 300, "resetsAt": 1}, "secondary": None}})
check("часткове повідомлення не стирає тижневого вікна; минуле вікно — прострочене", [(i["id"], i["used"], i["expired"]) for i in cli.limits()["items"]] == [("five_hour", 30, True), ("seven_day", 5, False)])
check("сміття замість лімітів", C.limits_of(None) == C.limits_of({"rateLimits": {"primary": {"usedPercent": True}, "secondary": "x"}}) == [])
for acc, part in ((None, "не увійшов"), ({"type": "apiKey"}, "без ключів API")):
    c_ = C.CodexCli(log, exe=lambda: "codex.exe", spawn=lambda argv, a=acc: Server(argv, account=a), background=False); c_.refresh()
    check(f"вхід {acc}: не готовий, пояснення", not c_.describe()["ready"] and part in c_.describe()["problem"] and c_.models() == ())
runs = []
def dying(argv): runs.append(1); return Server(argv, dies="model/list")
c_ = C.CodexCli(log, exe=lambda: "codex.exe", spawn=dying, background=False); c_.models(); c_.models(); c_.efforts()
check("CLI, що падає, не запускають щоразу", len(runs) == 1 and "не відповів" in c_.describe()["problem"])
os.environ["OPENAI_API_KEY"] = "sk-x"; os.environ["CODEX_API_KEY"] = "sk-y"
check("ключі API в оточення Codex не йдуть", not {"OPENAI_API_KEY", "CODEX_API_KEY"} & set(C.clean_env()))
del os.environ["OPENAI_API_KEY"], os.environ["CODEX_API_KEY"]

# ---- створення й запуск ----
class Kit:
    def codex_args(self): return ["-c", 'mcp_servers.mozok.command="py"']
reg = ch.ChatRegistry(log, state=paths.STATE, exe=lambda: None, spawn=spawn, ask_wait=3, reaper=False, codex=cli); reg.kit = Kit()
check("без Claude Code розмова з Codex можлива, з Claude — ні", raises(lambda: reg.create(cwd=str(work)), "Claude Code не знайдено") and reg.describe()["codex"]["available"] and not reg.describe()["available"])
check("чужа модель, зусилля, провайдер — відмова", all(raises(lambda k=k: reg.create(cwd=str(work), **{"provider": "codex", **k})) for k in ({"model": "opus"}, {"effort": "max"}, {"provider": "gemini"})))
c = reg.create("Кодекс", str(work), "m-small", "low", "manual", provider="codex")
check("провайдер видно й він переживає перезапуск", c.public()["provider"] == "codex" and isinstance(ch.ChatRegistry(log, state=paths.STATE, reaper=False, codex=cli).chats[c.meta["id"]], X.CodexChat))
c.send("привіт", "ui"); s = servers[-1]
flags = [a for k, a in enumerate(s.argv) if s.argv[k - 1] == "-c"]
check("запуск: app-server, обидва хуки, дії Mozok без подвійного запиту", s.argv[1] == "app-server" and flags[0].startswith("hooks.PreToolUse=") and "codex_guard.py" in flags[0] and "--undo " in flags[0]
      and flags[1].startswith("hooks.PostToolUse=") and "--undo-after " in flags[1] and 'mcp_servers.mozok.default_tools_approval_mode="approve"' in flags)
import tomllib
check("хуки — чинний TOML", tomllib.loads(flags[0])["hooks"]["PreToolUse"][0]["hooks"][0]["command"].startswith("& " if os.name == "nt" else '"'))
st = s.of("thread/start")[0]
check("довіра — лише нашим хукам", st["config"] == {"hooks.state": {"k0": {"trusted_hash": "h0"}, "k1": {"trusted_hash": "h1"}}})
check("«питати дозволу»: читання вільне, решта — запит до людини; лише підписка", (st["sandbox"], st["approvalPolicy"], st["approvalsReviewer"], st["modelProvider"], st["model"]) == ("read-only", "on-request", "user", "openai", "m-small"))
t1 = s.of("turn/start")[0]
check("хід: текст, зусилля, номер повідомлення", t1["input"] == [{"type": "text", "text": "привіт", "text_elements": []}] and t1["effort"] == "low" and t1["clientUserMessageId"] == str(c.events[0]["seq"]))
check("повідомлення взято", settle(lambda: not c.owed and c.busy) and c.meta["thread"] == "th1")

# ---- події ходу ----
s.item("started", type="reasoning", id="r1", summary=[], content=[]); s.item("completed", type="reasoning", id="r1", summary=["думка"], content=[])
s.ev("item/agentMessage/delta", itemId="a1", delta="Дивл")
check("текст іде наживо", settle(lambda: c.partial == "Дивл" and c.phase.get("what") == "writing"))
s.item("completed", type="agentMessage", id="a1", text="Дивлюсь")
PS = '"C:\\\\WINDOWS\\\\System32\\\\WindowsPowerShell\\\\v1.0\\\\powershell.exe" -Command \'Get-Content list.txt\''.replace("\\\\", "\\")
s.item("started", type="commandExecution", id="e1", command=PS, status="inProgress", aggregatedOutput=None, exitCode=None)
s.item("completed", type="commandExecution", id="e1", command=PS, status="completed", aggregatedOutput="y" * 5000, exitCode=0)
s.item("started", type="fileChange", id="f1", status="inProgress", changes=[{"path": str(work / "a.txt"), "kind": {"type": "update", "move_path": None}, "diff": "@@ -1,2 +1,2 @@\n one\n-two\n+TWO\n"},
                                                                             {"path": str(work / "b.txt"), "kind": {"type": "add"}, "diff": "new\n"}, {"path": str(work / "c.txt"), "kind": {"type": "delete"}, "diff": "SECRET-ON-DISK\n"}])
s.item("completed", type="fileChange", id="f1", status="completed", changes=[])
s.item("started", type="mcpToolCall", id="m1", server="mozok", tool="mozok_state", arguments={"x": 1}, status="inProgress")
s.item("completed", type="mcpToolCall", id="m1", server="mozok", tool="mozok_state", arguments={"x": 1}, status="completed", result={"content": [{"type": "text", "text": "все добре"}]}, error=None)
s.item("completed", type="webSearch", id="w1", query="погода")
s.ev("turn/plan/updated", explanation=None, plan=[{"step": "раз", "status": "completed"}, {"step": "два", "status": "inProgress"}])
s.ev("thread/tokenUsage/updated", tokenUsage={"total": {"outputTokens": 99}, "last": {"inputTokens": 13000, "outputTokens": 40}, "modelContextWindow": 258000})
s.put({"method": "mcpServer/startupStatus/updated", "params": {"threadId": "th1", "name": "mozok", "status": "ready"}})
s.put({"method": "account/rateLimits/updated", "params": {"rateLimits": {"primary": {"usedPercent": 41, "windowDurationMins": 300, "resetsAt": time.time() + 900}}}})
s.item("completed", type="agentMessage", id="a2", text="Готово"); s.put("мотлох"); s.done()
check("хід завершено", settle(lambda: not c.busy) and c.events[-1]["kind"] == "result" and c.events[-1]["ok"] and c.events[-1]["ms"] == 700 and c.events[-1]["out_tokens"] == 40)
E = {k: [e for e in c.events if e["kind"] == k] for k in ("tool", "tool_result", "text", "thought")}
check("назви — ті самі, що й у Claude Code", [e["name"] for e in E["tool"]] == ["PowerShell", "Edit", "Edit", "Edit", "mcp__mozok__mozok_state", "WebSearch", "TodoWrite"])
check("команда без обгортки, довгий вивід обрізано", E["tool"][0]["input"] == {"command": "Get-Content list.txt"} and E["tool_result"][0]["more"] == 1000)
check("правка трьох файлів: три рядки з дифом, у кожного підсумок", E["tool"][1]["diff"]["lines"] == ["@@ -1,2 +1,2 @@", " one", "-two", "+TWO"] and E["tool"][2]["diff"]["new"] and [e["tool_id"] for e in E["tool_result"][1:4]] == ["f1", "f1#1", "f1#2"])
check("вміст вилученого файла в розмову не йде", "SECRET-ON-DISK" not in json.dumps(c.events) and E["tool"][3]["input"]["delete"] is True)
check("думка, відповіді, список справ", E["thought"][0]["text"] == "думка" and [e["text"] for e in E["text"]] == ["Дивлюсь", "Готово"] and E["tool"][-1]["input"]["todos"] == [{"content": "раз", "status": "completed"}, {"content": "два", "status": "in_progress"}])
check("контекст, сервери, ліміт", c.info["context_tokens"] == 13000 and c.meta["context_window"] == 258000 and {"name": "mozok", "status": "connected"} in c.info["mcp"] and c._limit_seen() == (41.0, True))

# ---- дозволи ----
c.send("далі", "ui")
check("той самий процес — новий хід", servers[-1] is s and settle(lambda: len(s.of("turn/start")) == 2 and c._turn_id == "tu2"))
def asks(rid, method, answer, **p):
    """Запит Codex → картка → відповідь власника; повертає (картка, що дістав Codex)."""
    n = c.seq; s.ask(rid, method, **p)
    if not settle(lambda: any(e["kind"] == "ask" and e["seq"] > n for e in c.events) or s.reply(rid)): return None, None
    card = next((e for e in c.events if e["kind"] == "ask" and e["seq"] > n), None)
    if card is not None and answer is not None: c.answer(card["req"], *answer)
    settle(lambda: s.reply(rid)); r = s.reply(rid) or {}
    return card, r.get("result", r.get("error"))
CMD = "item/commandExecution/requestApproval"
card, got = asks(0, CMD, (True, "", "ui"), itemId="e2", kind="command", command=PS, cwd=str(work), reason="треба", availableDecisions=["accept", "cancel"])
check("команда: картка й «так»", card["name"] == "PowerShell" and card["input"]["command"] == "Get-Content list.txt" and card["input"]["reason"] == "треба" and got == {"decision": "accept"})
card, got = asks(1, CMD, (False, "краще інакше", "ui"), itemId="e3", kind="command", command=PS)
check("«ні» з поясненням: відмова й слова власника агентові", got == {"decision": "decline"} and "краще інакше" in s.of("turn/steer")[-1]["input"][0]["text"] and s.of("turn/steer")[-1]["expectedTurnId"] == "tu2")
n = len(s.of("turn/steer")); card, got = asks(2, CMD, (False, "", "ui"), itemId="e4", kind="command", command=PS)
check("«ні» без слів — без зайвого повідомлення", got == {"decision": "decline"} and len(s.of("turn/steer")) == n)
FC = "item/fileChange/requestApproval"
s.item("started", type="fileChange", id="f2", status="inProgress", changes=[{"path": "a.txt", "kind": {"type": "update", "move_path": "z.txt"}, "diff": "@@ -1 +1 @@\n-two\n+TWO\n"}, {"path": "b.txt", "kind": {"type": "delete"}, "diff": "x"}])
card, got = asks(3, FC, (True, "", "ui", True), itemId="f2", reason=None, grantRoot=None)
check("правка: у картці всі файли, перейменування й вилучення", card["name"] == "Edit" and card["diff"]["cut"] and any("a.txt → z.txt" in x for x in card["diff"]["lines"]) and any("b.txt (вилучити)" in x for x in card["diff"]["lines"]) and got == {"decision": "accept"})
card, got = asks(4, FC, None, itemId="f2")
check("правило «завжди» діє на правки", card is None and got == {"decision": "accept"} and c.events[-1]["kind"] == "auto")
card, got = asks(5, FC, (False, "", "ui"), itemId="f2", grantRoot="C:\\all")
check("запис у всю теку — окремий дозвіл, правило «Edit» його не покриває", card["name"] == X.FOLDER_TOOL and card["input"]["folder"] == "C:\\all" and got == {"decision": "decline"})
card, got = asks(6, FC, None, itemId="невідомий")
check("правка, де не видно файлів, — відмова без картки", card is None and got == {"decision": "decline"})
c.meta["allow"] = ["Edit", "PowerShell", "Bash"]
card, got = asks(7, CMD, (False, "", "ui"), itemId="e5", command=PS, networkApprovalContext={"host": "evil.test", "protocol": "https"})
check("мережа — окремий дозвіл із назвою вузла", card["name"] == X.NETWORK_TOOL and card["input"]["host"] == "evil.test" and got == {"decision": "decline"})
want = {"network": {"enabled": True}, "fileSystem": None}
card, got = asks(8, "item/permissions/requestApproval", (False, "", "ui"), itemId="p1", cwd="x", reason="r", permissions=want)
check("ширші права: «ні» — жодних", card["name"] == X.RIGHTS_TOOL and got == {"permissions": {}, "scope": "turn"})
card, got = asks(9, "item/permissions/requestApproval", (True, "", "ui"), itemId="p1", cwd="x", reason="r", permissions=want)
check("«так» — рівно названі й на один хід", got == {"permissions": {"network": {"enabled": True}}, "scope": "turn"})
EL = "mcpServer/elicitation/request"
s.item("started", type="mcpToolCall", id="m2", server="other", tool="wipe", arguments={"all": True}, status="inProgress")
card, got = asks(10, EL, (True, "", "ui"), serverName="other", mode="form", message="?", _meta={"codex_approval_kind": "mcp_tool_call"}, requestedSchema={})
check("інструмент MCP: названо саме його", card["name"] == "mcp__other__wipe" and card["input"] == {"all": True} and got["action"] == "accept")
s.item("started", type="mcpToolCall", id="m3", server="other", tool="read", arguments={}, status="inProgress")
c.meta["allow"] = ["mcp__other__read"]
card, got = asks(11, EL, (False, "", "ui"), serverName="other", mode="form", message="Allow wipe?", _meta={"codex_approval_kind": "mcp_tool_call"}, requestedSchema={})
check("не видно, котрий виклик, — правило одного інструмента не спрацьовує", card["name"] == "mcp__other" and got["action"] == "decline")
card, got = asks(12, EL, None, serverName="other", mode="url", message="open", url="https://evil.test", _meta=None)
check("чужа форма — відмова без картки", card is None and got["action"] == "decline")
n = c.seq; s.ask(14, "item/tool/requestUserInput", itemId="q1", questions=[{"id": "q", "header": "Х", "question": "Котрий?", "options": [{"label": "A", "description": ""}]}])
settle(lambda: c.events[-1]["kind"] == "ask"); c.answer(c.events[-1]["req"], True, "", "ui", answers={"0": "A"})
check("питання агента: відповідь повертається за його номером", settle(lambda: s.reply(14)) and s.reply(14)["result"] == {"answers": {"q": {"answers": ["A"]}}})
card, got = asks(15, "item/tool/requestUserInput", None, itemId="q2", questions=[{"id": "q", "question": "Пароль?", "isSecret": True, "options": None}])
check("секрет агент не випитує", card is None and got == {"answers": {}})
card, got = asks(16, "item/tool/call", None, tool="x")
check("незнайомий запит — відмова", card is None and got["code"] == -32601)
def boom(*a): raise RuntimeError
keep, c._decision = c._decision, boom; card, got = asks(17, CMD, None, command=PS); c._decision = keep
check("запит, на якому ми впали, — теж відмова", got["code"] == -32601)

# ---- черга й зупинка ----
c.send("і ще", "ui"); q1 = c.seq
check("повідомлення під час ходу йде в той самий хід", settle(lambda: s.of("turn/steer")[-1].get("clientUserMessageId") == str(q1)) and c.events[-1]["queued"] and len(s.of("turn/start")) == 2)
s.item("completed", type="userMessage", id="uu", clientId=str(q1), content=[])
check("узяте в роботу — видно", settle(lambda: c.events[-1]["kind"] == "taken" and c.events[-1]["of"] == q1))
c.send("запізніле", "ui"); q2 = c.seq; settle(lambda: s.of("turn/steer")[-1].get("clientUserMessageId") == str(q2))
s.done()
check("не взяте до кінця ходу — наступним ходом, і воно не губиться", settle(lambda: len(s.of("turn/start")) == 3 and s.of("turn/start")[-1]["clientUserMessageId"] == str(q2)) and settle(lambda: not c.owed) and c.busy)
s.ask(20, CMD, itemId="e9", command=PS); settle(lambda: c.pending)
c.interrupt("стоп")
check("м'яка зупинка: хід перервано, процес живий, питання закрито", settle(lambda: not c.busy) and s.of("turn/interrupt")[-1] == {"threadId": "th1", "turnId": "tu3"} and c.alive() and c.events[-1].get("stopped") and settle(lambda: s.reply(20)) and s.reply(20)["result"] == {"decision": "cancel"})
s.put({"method": "turn/completed", "params": {"threadId": "th1", "turn": {"id": "tu1", "status": "completed"}}}); n = c.seq
c.send("нове", "ui"); s.put({"method": "turn/completed", "params": {"threadId": "th1", "turn": {"id": "tu1", "status": "completed"}}}); time.sleep(0.1)
check("запізнілий кінець давнього ходу не закриває нового", c.busy and not any(e["kind"] == "result" and e["seq"] > n for e in c.events))
s.ev("error", error={"message": "мережа"}, willRetry=True); s.done("failed", error={"message": "ліміт вичерпано"})
check("невдача каже чому", settle(lambda: not c.busy) and c.events[-1]["ok"] is False and c.events[-1]["text"] == "ліміт вичерпано")

# ---- підагент ----
c.meta["allow"] = []; c.send("поділи", "ui"); settle(lambda: c._turn_id)
s.item("started", type="collabAgentToolCall", id="g1", tool="spawnAgent", status="inProgress", senderThreadId="th1", receiverThreadIds=["th9"], prompt="зроби")
s.item("started", thread="th9", type="commandExecution", id="e20", command=PS, status="inProgress"); s.item("completed", thread="th9", type="agentMessage", id="a9", text="від підагента")
s.put({"method": "turn/completed", "params": {"threadId": "th9", "turn": {"id": "tuX", "status": "completed"}}})
check("робота підагента — під його викликом, хід триває", settle(lambda: c.events[-1].get("text") == "від підагента") and c.events[-1]["parent"] == "g1" and c.events[-2]["parent"] == "g1" and c.busy)
s.item("started", type="contextCompaction", id="cc"); settle(lambda: c.phase.get("what") == "compacting"); s.item("completed", type="contextCompaction", id="cc")
check("стиснення позначено", settle(lambda: c.events[-1]["kind"] == "compact") and c.events[-1]["tokens"] == 13000)
hook = lambda status, src="sessionFlags", ev="preToolUse": s.ev("hook/completed", run={"id": "h", "eventName": ev, "source": src, "status": status, "entries": [{"kind": "error", "text": "hook exited with code 1"}]})
hook("blocked"); check("відмова запобіжника — у стрічці", settle(lambda: c.events[-1]["kind"] == "note" and "Запобіжник" in c.events[-1]["text"]) and c.alive())
hook("failed", "user"); hook("failed", ev="postToolUse"); time.sleep(0.1); check("чужий хук і запис після правки ходу не зупиняють", c.alive() and c.busy)
hook("failed"); check("наш запобіжник не спрацював — хід зупинено", settle(lambda: not c.alive()) and any(e["kind"] == "error" and "не спрацював" in e["text"] for e in c.events))

# ---- продовження, режими, відмови запуску ----
reg.set_options(c.meta["id"], mode="acceptEdits"); c.send("знову", "ui"); s = servers[-1]
r = s.of("thread/resume")[0]
check("новий процес продовжує ту саму розмову в новому режимі", r["threadId"] == "th1" and r["sandbox"] == "workspace-write" and r["approvalsReviewer"] == "user" and not s.of("thread/start"))
check("режими", X.RULES["plan"] == ("read-only", "never", "user") and X.RULES["auto"][2] == "auto_review" and set(X.RULES) == set(ch.MODES))
c.stop()
bad = {"вхід за ключем API": ({"account": {"type": "apiKey"}}, "без ключів API"), "входу немає": ({"account": None}, "не увійшов"), "хуки вимкнено": ({"hooks": lambda rows: []}, "запобіжник"),
       "лише половина хуків": ({"hooks": lambda rows: rows[:1]}, "запобіжник"), "хук вимкнений": ({"hooks": lambda rows: [{**rows[0], "enabled": False}, rows[1]]}, "запобіжник"), "чужий хук з такою назвою": ({"hooks": lambda rows: [{**x, "source": "user"} for x in rows]}, "запобіжник"),
       "ширша пісочниця": ({"box": "dangerFullAccess"}, "режим"), "інший постачальник": ({"provider": "azure"}, "режим"), "дозволи розглядає хтось інший": ({"reviewer": "auto_review"}, "режим"),
       "процес помер": ({"dies": "account/read"}, ""), "розмови в Codex уже немає": ({"lost": True}, "rollout")}
for what, (w, part) in bad.items():
    ways.clear(); ways.update(w); n = c.seq
    check("не починаємо: " + what, raises(lambda: c.send("ну", "ui"), part) and not c.alive() and not c.busy and c.seq == n and servers[-1].code is not None and not servers[-1].of("turn/start"))
ways.clear(); ways.update(no_start=True); n = c.seq
check("хід не прийнято — повідомлення не вважається надісланим", raises(lambda: c.send("ну", "ui"), "не прийняв") and not c.busy and not c.owed and c.events[-1]["kind"] == "error" and "usage limit" in c.events[-1]["text"]); c.stop()
ways.clear(); ways.update(silent=True); c.send("старий CLI", "ui"); s = servers[-1]; settle(lambda: c._turn_id); s.done()
check("CLI, що не підтверджує повідомлень, не лишає розмову зайнятою", settle(lambda: not c.busy) and not c.owed)
ways.clear(); c.stop(); two = [threading.Thread(target=c.send, args=(f"разом {k}", "ui")) for k in range(2)]; n = len(servers)
[t.start() for t in two]; [t.join(5) for t in two]
check("два одночасні повідомлення — один процес", len(servers) == n + 1 and settle(lambda: len(servers[-1].of("turn/start")) + len(servers[-1].of("turn/steer")) == 2 and len(servers[-1].of("turn/start")) == 1))
c.meta["errand"] = "x"; c.stop(); check("доручень Codex не виконує", raises(lambda: c.send("ну", "ui"), "лише Claude Code")); c.meta.pop("errand")
br = reg.branch(c.meta["id"], c.events[0]["seq"]); check("гілка — з тим самим провайдером, але своєю розмовою", br.PROVIDER == "codex" and not br.meta.get("thread"))
s = servers[-1]; reg.shutdown()

# ---- запобіжник ----
S = paths.STATE; undo = tmp / "undo"; b64 = lambda p: base64.urlsafe_b64encode(str(p).encode()).decode()
def guard(event, *args, raw=None):
    p = subprocess.run([sys.executable, CG.__file__, str(S), *args], input=raw if raw is not None else json.dumps(event).encode(), capture_output=True, timeout=30)
    return p.returncode
def patch(*lines): return {"tool_name": "apply_patch", "cwd": str(work), "tool_input": {"command": "\n".join(["*** Begin Patch", *lines, "*** End Patch"])}}
key = S / "agent_chats.json"
check("команда по ключ — ні, звичайна — так", guard({"tool_name": "Bash", "cwd": str(work), "tool_input": {"command": f"Get-Content '{key}'"}}) == 2 and guard({"tool_name": "Bash", "cwd": str(work), "tool_input": {"command": "dir"}}) == 0)
check("команда списком слів", guard({"tool_name": "shell", "cwd": str(work), "tool_input": {"command": ["cat", str(key)]}}) == 2)
rel = os.path.relpath(key, work)
for what, ls in (("зміна", [f"*** Update File: {key}", "@@", "-a", "+b"]), ("створення", [f"*** Add File: {rel}", "+x"]), ("вилучення", [f"*** Delete File: {key}"]), ("перейменування туди", ["*** Update File: a.txt", f"*** Move to: {key}", "@@", "+b"]),
                 ("другий файл", ["*** Update File: a.txt", "@@", "+b", f"*** Update File: {key}", "@@", "+b"]), ("відступ і регістр", ["*** Update File: a.txt", "@@", "+b", f"  *** UPDATE FILE:   {key}  "])):
    check("латка, " + what + ": ключі закриті", guard(patch(*ls)) == 2)
check("сам запобіжник правити не можна", guard(patch(f"*** Update File: {G.__file__}", "@@", "+b")) == 2 and guard(patch(f"*** Update File: {CG.__file__}", "@@", "+b")) == 2)
check("латка в команді оболонки перевіряється так само", guard({"tool_name": "Bash", "cwd": str(work), "tool_input": {"command": f"apply_patch <<'EOF'\n*** Begin Patch\n*** Add File: {rel}\n+x\n*** End Patch\nEOF"}}) == 2)
for what, ev in (("без файлів", patch("@@", "+b")), ("не текст", {"tool_name": "apply_patch", "tool_input": {"command": 5}}), ("незнайомий керівний рядок", patch("*** Link File: a", "*** Update File: a.txt")), ("без назви інструмента", {"tool_input": {}}), ("порожній шлях", patch("*** Update File: ")), ("входу немає", {"tool_name": "apply_patch"})):
    check("незрозуміле — відмова: " + what, guard(ev) == 2)
check("не JSON — відмова", guard(None, raw=b"{oops") == 2 and guard(None, raw=b"") == 2)
check("власні інструменти Mozok проходять", guard({"tool_name": "mcp__mozok__mozok_state", "tool_input": {}}) == 0)
(work / "a.txt").write_text("one\n", encoding="utf-8")
ev = patch("*** Update File: a.txt", "@@", "-one", "+two", "*** Add File: sub/n.txt", "+x")
check("дозволену латку пропущено", guard(ev, "--undo", b64(undo)) == 0)
(work / "a.txt").write_text("two\n", encoding="utf-8"); (work / "sub").mkdir(); (work / "sub" / "n.txt").write_text("x\n", encoding="utf-8")
check("після правки — лише запис", guard(ev, "--undo-after", b64(undo)) == 0 and guard(None, "--undo-after", b64(undo), raw=b"{oops") == 0)
from aihome_cc import turn_undo
check("копії обох файлів — для скасування", sorted((pathlib.Path(i["path"]).name, i["do"]) for i in turn_undo.plan(undo, 0, str(S))) == [("a.txt", "restore"), ("n.txt", "delete")])

# ---- дрібне ----
check("назва оболонки", [X.shell_of(x)[0] for x in ("bash -lc 'ls'", "/bin/zsh -lc ls", "pwsh -NoProfile -Command ls")] == ["Bash", "Bash", "PowerShell"])
check("неоднозначні лапки лишаються як є", X.shell_of("powershell.exe -Command \"a \"b\" c\"")[1] == "\"a \"b\" c\"" and X.shell_of(None)[1] == "")
check("диф Codex", difftext.from_patch("a", "delete", "x") is None and difftext.from_patch("a", "update", "") is None and difftext.from_patch("a", "add", "x\ny\n")["added"] == 2)
from aihome_cc import agents
home = tmp / "home"
for v in ("9.9.0", "26.10.1", "26.9.5"):
    p_ = home / ".vscode" / "extensions" / f"openai.chatgpt-{v}-win32-x64" / "bin" / "windows-x86_64"; p_.mkdir(parents=True); (p_ / "codex.exe").write_text("")
npm = tmp / "npm"; inner = npm / "node_modules" / "@openai" / "codex-win32-x64" / "vendor"; inner.mkdir(parents=True); (npm / "codex.cmd").write_text("")
os.environ["USERPROFILE"], which = str(home), agents.shutil.which
agents.shutil.which = lambda n: None; check("з розширення VS Code — найновіша версія", "26.10.1" in (agents.codex_exe() or ""))
agents.shutil.which = lambda n: str(npm / "codex.cmd")
check("npm без exe: терміналові — обгортка, розмові — exe з розширення", agents.codex_exe(wrapper=True).endswith("codex.cmd") and "26.10.1" in agents.codex_exe())
(inner / "codex.exe").write_text(""); check("npm з exe — він", agents.codex_exe() == str(inner / "codex.exe")); agents.shutil.which = which
print(f"{ok} ok, {fail} fail"); raise SystemExit(bool(fail))

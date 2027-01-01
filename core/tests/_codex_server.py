"""Підставний `codex app-server` для тестів: відповідає рядками, вигляд яких знято з живого codex-cli 0.180 (знеособлено)."""
import json, queue, time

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
    def item(self, when, thread="th1", guarded=True, **it):
        if guarded and when == "started" and it.get("type") in ("commandExecution", "fileChange"):       # так робить справжній Codex: спершу хук, потім дія
            self.ev("hook/completed", thread, run={"id": "pre-tool-use:0:C:\\x\\config.toml:" + it["id"], "eventName": "preToolUse", "source": "sessionFlags", "status": "completed", "entries": []})
        self.ev("item/" + when, thread, item=it)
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
        elif me == "config/read": say({"config": {"mcp_servers": w.get("mcp", {"mozok": {}, "foreign": {}}), **w.get("cfg", {})}})
        elif me == "hooks/list":
            rows = [{"key": f"k{k}", "currentHash": f"h{k}", "eventName": e, "source": "sessionFlags", "handlerType": "command", "enabled": True, "trustStatus": "untrusted",
                     "command": next(a for a in self.argv if a.startswith(f"hooks.{e[0].upper() + e[1:]}="))} for k, e in enumerate(("preToolUse", "postToolUse"))]
            alien = {**rows[0], "key": "alien", "currentHash": "hx", "source": "user", "command": "codex_guard.py evil"}
            say({"data": [{"cwd": p["cwds"][0], "hooks": w["hooks"](rows) if "hooks" in w else [*rows, alien], "errors": [], "warnings": []}]})
        elif me in ("thread/start", "thread/resume"):
            if w.get("broken"): return no("зайнято, спробуйте за мить")
            if w.get("lost") and me == "thread/resume": return no("no rollout found")
            say({"thread": {"id": p.get("threadId") or "th1"}, "model": p.get("model") or "m-big", "modelProvider": w.get("provider", "openai"), "instructionSources": w.get("sources", []), "approvalPolicy": w.get("when", p["approvalPolicy"]), "approvalsReviewer": w.get("reviewer", p["approvalsReviewer"]),
                 "sandbox": {"type": w.get("box") or {"read-only": "readOnly", "workspace-write": "workspaceWrite"}[p["sandbox"]], "networkAccess": False, "writableRoots": [], **w.get("limits", {})}})
        elif me == "turn/start":
            if w.get("no_start"): return no("usage limit reached")
            self.turns += 1
            if w.get("flash"): self.done("failed", error={"message": "ліміт"}); return say({"turn": {"id": f"tu{self.turns}"}})      # миттєва невдача: кінець раніше за відповідь
            say({"turn": {"id": f"tu{self.turns}"}}); self.ev("turn/started", turn={"id": f"tu{self.turns}"})
            if not w.get("silent"): self.item("completed", type="userMessage", id=f"u{i}", clientId=p.get("clientUserMessageId"), content=[])
        elif me == "turn/steer":
            if w.get("no_steer"): w["no_steer"](self); return no("no active turn")
            if w.get("late_steer"): self.done()
            say({"turnId": p["expectedTurnId"]})
        elif me == "turn/interrupt":
            say({}); self.item("completed", type="agentMessage", id="x", text="ще слово"); self.done("interrupted")

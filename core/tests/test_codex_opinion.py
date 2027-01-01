"""AH-347: друга думка, яку дає Codex, і відомості про його пам'ять."""
import json, logging, os, pathlib, tempfile, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import codex_memory as CM, codex_rpc, i18n, opinion_agent as OA, second_opinion as so

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)
def err(fn, *a):
    try: fn(*a)
    except ValueError as e: return str(e) or "?"
    return ""

def err2(fn):
    try: fn()
    except so.OpinionError as e: return str(e)
    return ""

log = logging.getLogger("t"); log.disabled = True
OFFER = [{"id": "big", "default": True}, {"id": "small", "default": False}]
word = json.dumps({"verdict": "doubts", "uk": "Спершу спитайте.", "en": "Ask first."}, ensure_ascii=False)
ev = lambda *rows: "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
said = lambda text: {"type": "item.completed", "item": {"id": "1", "type": "agent_message", "text": text}}

END = {"type": "turn.completed", "usage": {}}

# ---- модель ----
check("asked by Codex: another of its models", OA.other_model("codex", "codex", "big", OFFER) == "small" and OA.other_model("codex", "codex", "", OFFER) == "small")
check("asked by Codex on a model that is not the usual: the usual one", OA.other_model("codex", "codex", "small", OFFER) == "big")
check("asked by Claude: the usual one", OA.other_model("codex", "claude", "opus", OFFER) == "big")
check("the list is not known: no model is named", OA.other_model("codex", "codex", "big", ()) == "")
check("the only model checks itself", OA.other_model("codex", "codex", "big", OFFER[:1]) == "big")
check("Claude checks Codex", OA.other_model("claude", "codex", "big") == "sonnet" and OA.other_model("claude", "claude", "claude-sonnet-5") == "opus")

# ---- запуск ----
args = OA.codex_argv("codex", "small", 'Say "why"\nin two lines')
sets = [args[i + 1] for i, a in enumerate(args) if a == "-c"]
check("a short run that leaves nothing and reads no settings", args[:2] == ["codex", "exec"] and {"--ephemeral", "--ignore-user-config", "--ignore-rules", "--json"} <= set(args) and args[args.index("-s") + 1] == "read-only")
check("no commands, apps, skills, web or subagents", {"features.shell_tool=false", "features.apps=false", "features.plugins=false", "skills.include_instructions=false", 'web_search="disabled"', "agents.enabled=false"} <= set(sets))
task = next(s for s in sets if s.startswith("developer_instructions="))
check("the task is one quoted value", json.loads(task.split("=", 1)[1]).startswith('Say "why"\nin two lines') and "\n" not in task)
check("the data comes by stdin", args[-1] == "-" and args[args.index("-m") + 1] == "small" and "-m" not in OA.codex_argv("codex", "", "x"))

# ---- відповідь ----
good = ev({"type": "thread.started", "thread_id": "t"}, {"type": "turn.started"}, {"type": "item.completed", "item": {"id": "0", "type": "reasoning", "text": "…"}}, said(word), {"type": "turn.completed", "usage": {}})
check("the opinion is read from the events", so.parse(good, "codex") == {"verdict": "doubts", "uk": "Спершу спитайте.", "en": "Ask first."})
check("…also in a fence and among other lines", so.parse("warning\n" + ev(said("```json\n" + word + "\n```"), END), "codex")["verdict"] == "doubts")
for kind in ("command_execution", "mcp_tool_call", "web_search", "file_change", "tool_call", "щось нове"):
    check(f"an action is not an opinion: {kind}", "почав дію" in err(so.parse, ev({"type": "item.started", "item": {"type": kind}}, said(word), END), "codex"))
check("an error is an error", "ліміт" in err(so.parse, ev(said(word), {"type": "turn.failed", "error": {"message": "ліміт"}}), "codex"))
lost = {"type": "error", "message": "Reconnecting... 1/5"}
check("a broken connection that came back is no failure", so.parse(ev(lost, said(word), END), "codex")["verdict"] == "doubts")
check("an unfinished turn is not an opinion, and says why", "Reconnecting" in err(so.parse, ev(said(word), lost), "codex") and err(so.parse, ev(said(word)), "codex"))
check("an error in any shape", "boom" in err(so.parse, ev({"type": "turn.failed", "error": "boom"}), "codex") and err(so.parse, ev({"type": "turn.failed"}), "codex"))
check("no words, other words or an unknown verdict: failed", all(err(so.parse, x, "codex") for x in (ev({"type": "turn.completed"}), ev(said("fine"), END), ev(said('{"verdict": "ok", "uk": "a", "en": "b"}'), END))))

# ---- хто дає думку ----
have, first, runs = {"claude": "claude", "codex": "codex"}, ["claude"], []
login, told = {"ready": True, "asked": True, "problem": ""}, {"account/read": {"account": {"type": "chatgpt"}}, "config/read": {"config": {}}}
class Said:
    def __init__(self, *a): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def call(self, method, params):
        if isinstance(told[method], Exception): raise told[method]
        return told[method]
OA.Session = Said
codex = types.SimpleNamespace(exe=lambda: have["codex"], _spawn=None, signed_in=lambda: login["ready"], describe=lambda retry=0: {"models": OFFER, **login})
chat = types.SimpleNamespace(PROVIDER="codex", meta={"title": "Р", "model": ""}, info={"model": "big"}, events=[{"kind": "user", "text": "Прошу"}, {"kind": "text", "text": "Перезапущу"}])
chats = types.SimpleNamespace(chats={"c": chat}, codex=codex, choice=types.SimpleNamespace(now=lambda: first[0], shown=lambda: first[0]))
f = types.SimpleNamespace(config={}, agents_on=True, chats=chats)
op = so.SecondOpinion(f, log, exe=lambda: have["claude"], run=lambda a, d: runs.append((a, d)) or good)
check("the usual agent gives it", op.describe()["by"] == "claude"); first[0] = "codex"; check("…whichever it is", op.describe()["by"] == "codex")
have["codex"] = ""; check("the usual one is gone: the other", op._reviewer() == ("claude", "claude")); have.update(codex="codex", claude="")
first[0] = "claude"; check("a computer with Codex only", op.describe() == {"mode": so.DEFAULT, "available": True, "by": "codex"})
have["codex"] = ""; check("no agent at all: not offered", not op.available() and op.describe()["by"] == ""); have["codex"] = "codex"

rec = {"id": "r", "state": "pending", "tool": "job_run", "title": "Secret-title", "target": "", "summary": "", "args": {}, "actor": "x"}; notes = []
op._store = lambda rid: types.SimpleNamespace(get=lambda _r: rec); op._note = lambda rid, o: notes.append(o)
op._keep("r", op._talk("c")); op._work("r")
check("a whole run: another Codex model, its name in the result", notes[-1]["state"] == "done" and notes[-1]["by"] == "codex" and notes[-1]["model"] == "small" and runs[-1][0][:2] == ["codex", "exec"])
check("the request is not on the command line", "Secret-title" in runs[-1][1] and "Secret-title" not in " ".join(runs[-1][0]))
told["account/read"] = {"account": {"type": "apiKey"}}; n = len(runs); op._work("r")
check("signed in with an API key: no run on the owner's money", notes[-1] == {"state": "failed"} and len(runs) == n)
told["account/read"] = codex_rpc.RpcError("x"); op._work("r"); check("the sign-in is not known: no run", notes[-1] == {"state": "failed"} and len(runs) == n)
told.update({"account/read": {"account": {"type": "chatgpt"}}, "config/read": {"config": {"cli_auth_credentials_store": "keyring"}}}); op._work("r")
check("where the sign-in is kept goes along", 'cli_auth_credentials_store="keyring"' in runs[-1][0] and notes[-1]["state"] == "done")
login.update(ready=False, problem="Codex не відповів"); check("one silence is not a sign-out: still offered", op._reviewer()[0] == "codex" and op.available())
from aihome_cc.codex_cli import LOGIN_KEY, NO_LOGIN
for why in (NO_LOGIN, LOGIN_KEY):
    login["problem"] = why; check("known to be signed out: not offered, and the button says why", not op.available() and why in err2(lambda: op.ask("r")))
op._work("r"); check("...but the run asks again: signed in meanwhile", notes[-1]["state"] == "done")
have["claude"] = "claude"; check("...and Claude gives it when it can", op._reviewer(sure=True)[0] == "claude"); have["claude"] = ""
login.update(ready=True, problem="")
run_ = op._run; op._run = lambda *a: {}["x"]; op._work("r"); op._run = run_; check("a KeyError in the run is failed too", notes[-1] == {"state": "failed"})
good_, good = good, 5; op._work("r"); good = good_; check("any surprise ends as failed, not as an endless check", notes[-1] == {"state": "failed"})
have["codex"] = ""; op._work("r"); check("no agent when the turn came: failed, not an opinion", notes[-1] == {"state": "failed"}); have["codex"] = "codex"

os.environ["OPENAI_API_KEY"] = "k"; seen = []
so.run_bounded, was = (lambda a, d, t, cwd, env: seen.append(env) or (0, "x", "")), so.run_bounded
so.run_cli(OA.codex_argv("codex", "", "p"), "{}"); so.run_bounded = was; del os.environ["OPENAI_API_KEY"]
check("a key from the environment is not used: the subscription is", "OPENAI_API_KEY" not in seen[0])
place = types.SimpleNamespace(run=lambda a, d, t: seen.append(a) or (0, good, ""))
check("agents of their own user: their service runs it", so.run_cli(args, "{}", place) == good and seen[-1] == args)

# ---- пам'ять Codex ----
answer, asked = [{"config": {"features": {"memories": True}}}], []
class Fake:
    def __init__(self, *a): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def call(self, method, params):
        asked.append(method)
        if isinstance(answer[0], Exception): raise answer[0]
        return answer[0]
CM.Session = Fake; cli = types.SimpleNamespace(exe=lambda: "codex", _spawn=None); t = [0.0]
os.environ["CODEX_HOME"] = tempfile.mkdtemp(); M = CM.CodexMemory(cli, mono=lambda: t[0])
check("memory is on: where it lies", M.describe() == {"on": True, "part": "", "folder": str(pathlib.Path(os.environ["CODEX_HOME"]) / "memories")})
M.describe(); check("not asked again at once", asked == ["config/read"])
answer[0] = {"config": {}}; t[0] = 61; check("not in the settings: off, as Codex has it", M.describe()["on"] is False)
answer[0] = {"config": {"features": {"memories": True}, "memories": {"generate_memories": False}}}; t[0] = 130; got = M.describe(); check("told to write nothing, yet it reads the old", got["on"] is True and got["part"] == "old")
answer[0]["config"]["memories"]["use_memories"] = False; t[0] = 195; check("neither writes nor reads: off", M.describe()["on"] is False)
answer[0] = codex_rpc.RpcError("x"); t[0] = 260; check("no answer is said, not guessed", M.describe()["on"] is None)
check("another user's folder is not shown", CM.CodexMemory(cli, True).describe()["folder"] == "")
check("no Codex: nothing to say", CM.CodexMemory(types.SimpleNamespace(exe=lambda: None)).describe() is None and CM.CodexMemory(None).describe() is None)
del os.environ["CODEX_HOME"]
check("the message has a translation", i18n.tr("На цьому комп'ютері немає ні Claude Code, ні Codex.", "en").startswith("Neither"))

# ---- сторінка «Пам'ять»: і відповідь на зміну каже про обох агентів ----
import asyncio
from aihome_cc import agent_memory
from aihome_cc.adapters import http_agents
class Memory:
    def __init__(self, *_a): pass
    def describe(self, place): return {"places": [], "items": []}
    def read(self, place, name): return {"title": "Т"}
    def save(self, *a): return {"title": "Т"}
    def delete(self, *a): return {"id": "d"}
    def restore(self, rid): return {"file": "a.md", "place": "p"}
real, agent_memory.AgentMemory = agent_memory.AgentMemory, Memory
answer[0] = {"config": {}}; site = types.SimpleNamespace(chats=types.SimpleNamespace(codex=cli, exe=lambda: None, chats={}), journal=types.SimpleNamespace(add=lambda *a: None))
class G:
    v1 = staticmethod(lambda fn, *_a: fn)
    def __getattr__(self, _n): return lambda *a, **k: None
ends = {(r.path, m): r.endpoint for r in http_agents.routes(site, G()) for m in (getattr(r, "methods", None) or ())}; agent_memory.AgentMemory = real
def post(body):
    async def js(): return body
    return json.loads(asyncio.run(ends["/api/v1/memory", "POST"](types.SimpleNamespace(json=js, state=types.SimpleNamespace(actor="x")))).body)
for body in ({"body": "x"}, {"delete": True}, {"restore": "d"}):
    got = post(body); check(f"both agents in the answer to {next(iter(body))}", got.get("claude") is False and got["codex"]["on"] is False)
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

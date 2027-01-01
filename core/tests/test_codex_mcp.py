"""Сервери MCP для Codex (AH-346): перелік, зміни, вхід і спільні маршрути. Codex замінено заступником, що тримає config.toml у пам'яті."""
import asyncio, copy, json, logging, re, threading, time, types
import _env  # noqa: F401 — ізольована тека даних
from _codex_server import Server
from aihome_cc import codex_mcp as c, codex_rpc, i18n, mcp_servers as m
from aihome_cc.adapters import http_mcp

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def said(fn):
    try: fn()
    except m.McpError as e: return str(e)
    return ""

USER = {"tool": {"command": "node", "args": ["srv.js", "--token", "ARGSECRET"], "env": {"API_KEY": "ENVSECRET", "MODE": "x"}, "tool_timeout_sec": 33},
        "web": {"url": "https://api.example.com/mcp?key=URLSECRET", "http_headers": {"Authorization": "HDRSECRET"}, "bearer_token_env_var": "T"},
        "asks": {"url": "https://login.example.com/mcp"}, "off": {"command": "x", "enabled": False}, "odd name": {"command": "y"}}
STATUS = {"data": [{"name": "tool", "authStatus": "unsupported", "runtimeStatus": "ready"}, {"name": "web", "authStatus": "bearerToken", "toolsError": "boom ENVSECRET"},
                   {"name": "asks", "authStatus": "notLoggedIn", "toolsError": "401"}, {"name": "here", "authStatus": "unsupported"},
                   {"name": "plug", "authStatus": "oAuth", "httpOrigin": "https://plug.example.com", "pluginId": "p1"}]}


class Codex(Server):
    user, project, writes, refuse, kinds, hung = {}, {}, [], None, [], None

    def write(self, s):
        q = json.loads(s); me, i, p = q["method"], q.get("id"), q.get("params") or {}
        Codex.kinds.append((me, tuple(self.argv)))
        if me == "config/read":
            return self.put({"id": i, "result": {"config": {"mcp_servers": {n: {"tool_timeout_sec": None, "enabled_tools": None, **d} for n, d in {**Codex.user, **(Codex.project if p.get("cwd") else {})}.items()}}}})
        if me == "mcpServerStatus/list":
            if Codex.hung: return Codex.hung(self)
            return self.put({"id": i, "result": STATUS})
        if me == "config/batchWrite":
            if Codex.refuse == "die": return self.kill()
            if Codex.refuse: return self.put({"id": i, "error": {"code": -32600, "message": Codex.refuse}})
            Codex.writes.append(p)
            for e in p["edits"]:
                *way, last = e["keyPath"].split("."); at = Codex.user
                for k in way[1:]: at = at[k]
                if isinstance(e["value"], dict) and None in e["value"].values(): return self.put({"id": i, "error": {"code": -32600, "message": "invalid type: null"}})
                if e["value"] is None: at.pop(last, None)
                else: at[last] = e["value"]
            return self.put({"id": i, "result": {"status": "ok"}})
        super().write(s)


log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
procs = []
def spawn(argv): procs.append(Codex(argv)); return procs[-1]
cli = types.SimpleNamespace(exe=lambda: "codex", _spawn=spawn)
ran = []
def runner(args, stdin, timeout):
    ran.append(args)
    return (1, "", "No authorization support detected for MCP server 'web' key=URLSECRET") if args[1] == "web" else (0, "Open https://login.example.com/?code=ONCE\nSuccessfully logged in", "")
Codex.user, Codex.project = copy.deepcopy(USER), {"here": {"command": "proj"}}
reg = c.CodexMcp(log, cli, cwd="C:/work", runner=runner)

L = reg.list(); S = {s["name"]: s for s in L["servers"]}; blob = json.dumps(L, ensure_ascii=False)
check("every server is listed", set(S) == {"tool", "web", "asks", "off", "odd name", "here", "plug"})
check("states", [S[n]["state"] for n in ("tool", "web", "asks", "off", "odd name", "plug")] == ["ok", "fail", "auth", "off", "unknown", "ok"])
check("scopes", [S[n]["scope"] for n in ("tool", "here", "plug")] == ["user", "project", "plugin"])
check("only the user's own servers can be changed", S["tool"]["editable"] and S["tool"]["removable"] and not any(S[n][k] for n in ("here", "plug", "odd name") for k in ("editable", "removable")))
check("no secret value leaves the core", not any(x in blob for x in ("URLSECRET", "HDRSECRET", "ARGSECRET", "ENVSECRET")))
check("names of variables and headers are shown", S["tool"]["env"] == ["API_KEY", "MODE"] and S["web"]["headers"] == ["Authorization"])
check("hidden values are marked", S["tool"]["args_hidden"] and S["web"]["url_hidden"])
check("Codex knows no SSE and no project scope", L["transports"] == ["stdio", "http"] and L["scopes"] == ["user"])
n = len(procs); reg.list(); check("the list is cached", len(procs) == n)
check("every session is closed", all(p.code is not None for p in procs))

reg.add({"name": "gh", "transport": "http", "url": "https://x.example.com/mcp", "headers": {"X-Key": "NEWSECRET"}})
check("adding uses Codex's own names of fields", Codex.user["gh"] == {"url": "https://x.example.com/mcp", "http_headers": {"X-Key": "NEWSECRET"}})
check("a secret never gets into a command line", not any("NEWSECRET" in " ".join(a) for _m, a in Codex.kinds))
check("SSE is refused in words", "SSE" in said(lambda: reg.add({"name": "s", "transport": "sse", "url": "http://x.example.com/"})))
check("project scope is refused", "одного проєкту" in said(lambda: reg.add({"name": "s", "command": "x", "scope": "local"})))
check("duplicate", "уже є" in said(lambda: reg.add({"name": "gh", "command": "x"})))
Codex.user["late"] = {"command": "z", "enabled": False, "cwd": "C:/x"}
check("a server added outside Mozok is seen before a change", "уже є" in said(lambda: reg.add({"name": "late", "command": "x"})))
check("a name cannot become a path in the config", "Назва" in said(lambda: reg.add({"name": "a.b", "command": "x"})))

reg.update("tool", {"transport": "stdio", "command": "node", "env": {"API_KEY": "", "NEW": "1"}})
check("only the changed field is written", [e["keyPath"] for e in Codex.writes[-1]["edits"]] == ["mcp_servers.tool.env"])
check("empty value keeps the old one, foreign fields stay", Codex.user["tool"] == {**USER["tool"], "env": {"API_KEY": "ENVSECRET", "NEW": "1"}})
reg.update("web", {"transport": "http", "headers": {}})
check("a removed field is removed", "http_headers" not in Codex.user["web"] and Codex.user["web"]["bearer_token_env_var"] == "T" and "URLSECRET" in Codex.user["web"]["url"])
n = len(Codex.writes); check("no change, no write", not reg.update("web", {"transport": "http", "headers": {}})["changed"] and len(Codex.writes) == n)
reg.update("late", {"transport": "http", "url": "https://late.example.com/"})
check("another type replaces the whole entry", Codex.user["late"] == {"url": "https://late.example.com/", "enabled": False})
for who in ("here", "plug", "odd name"):
    check(f"«{who}» is not changed", "змінити не можна" in said(lambda: reg.update(who, {"command": "x"})))
check("a project server is removed in its file", ".codex/config.toml" in said(lambda: reg.remove("here")))
check("an unknown server", "немає" in said(lambda: reg.remove("nope")))
Codex.user["odd.name"] = {"command": "x"}; Codex.user["odd"] = {"command": "y", "name": "keep"}; was = copy.deepcopy(Codex.user)
check("a dotted name never reaches another server", "config.toml" in said(lambda: reg.remove("odd.name")) and Codex.user == was); del Codex.user["odd.name"], Codex.user["odd"]
check("signing out takes only a server's name", "немає" in said(lambda: reg.logout("--help")) and "немає" in said(lambda: reg.logout("nope")))
reg.remove("late"); check("removed", "late" not in Codex.user)

before = copy.deepcopy(Codex.user)
Codex.refuse = "Invalid configuration: invalid value ENVSECRET in `mcp_servers.tool`"
e = said(lambda: reg.update("tool", {"transport": "stdio", "command": "other", "env": {}}))
check("Codex's words with a value are not repeated", "ENVSECRET" not in e and "не прийняв" in e and Codex.user == before)
Codex.refuse = "die"; check("a dead process is said plainly", "завершив роботу" in said(lambda: reg.add({"name": "q", "command": "x"}))); Codex.refuse = None

def login(name):
    reg.login(name)
    next((t.join(5) for t in threading.enumerate() if t.name == f"mcp-login-{name}"), None)
    return reg._logins[name]
check("login", login("asks")["ok"] and ran[-1] == ["login", "asks"])
check("the link of the login page is not kept", "ONCE" not in json.dumps(reg.list()))
bad = login("web"); check("no login support is said plainly", bad["ok"] is False and "не підтримує" in bad["text"] and "URLSECRET" not in bad["text"])
n = len(ran); check("agents under another user do not log in here", "окремим користувачем" in said(lambda: c.CodexMcp(log, cli, runner=runner, own_login=False).logout("asks")) and len(ran) == n)
none = c.CodexMcp(log, types.SimpleNamespace(exe=lambda: None, _spawn=spawn))
check("no Codex: unavailable, not an error", none.list()["available"] is False)
deaf = lambda argv: Server(argv, deaf=("config/read",))
try:
    with codex_rpc.Session(deaf, "codex", 0.3) as s: s.call("config/read", {}); late = ""
except codex_rpc.RpcError as x: late = str(x)
check("silence ends", "немає відповіді" in late)

# ---- слова помилок мають переклад ----
uk = [f"{w[:1].upper()}{w[1:]}." for _k, w in c._KNOWN] + ["Codex відмовив.", "Codex не підтримує серверів SSE.", "Codex не має серверів для одного проєкту: вони спільні для всіх.", "Сервер не підтримує входу через браузер.",
      "Codex не завершив вхід: Codex відмовив.", "Codex не завершив вхід: неповне або суперечливе визначення сервера.", "Не вдалося запустити Codex: x", *(f"Claude Code: {w}" for w in ("Claude Code не відповів вчасно.", "Claude Code не знайдено на цьому комп'ютері.", "Невідомий тип сервера.", "Невідома область.")), "Для Claude Code сервер додано, а для Codex — ні: Сервер «x» уже є.", said(lambda: reg.add({"name": "gh", "command": "x"})), said(lambda: reg.add({"name": "n", "command": "x", "env": {"A": ""}})), said(lambda: reg.add({"name": "n", "transport": "http", "url": "https://x/", "headers": {"a b": "1"}})),
      said(lambda: reg.add({"name": "n"})), said(lambda: reg.add({"name": "n", "transport": "http"})), "Claude Code: " + said(lambda: reg.add({"name": "a.b"})), said(lambda: reg.update("plug", {})), said(lambda: reg.remove("plugin:x")), said(lambda: reg.remove("here")), said(lambda: reg.remove("nope")), said(lambda: c.CodexMcp(log, cli, own_login=False).logout("x"))]
left = [w for w in uk if re.search("[а-яіїєґ]", i18n.tr(w, "en"), re.I)]; check(f"every message has an English text {left}", left == [])

# ---- спільні маршрути ----
notes, claude = [], {"fail": ""}
class Claude(m.McpRegistry):
    def __init__(self): super().__init__(log, exe="x", runner=lambda *a: (0, "", "")); self.defs, self.asked = {}, 0
    def _definitions(self): return {n: ("user", d) for n, d in self.defs.items()}
    def _rows(self):
        self.asked += 1
        if claude["fail"]: raise m.McpError(claude["fail"])
        return [{"name": n, "state": "ok", "status": "", "transport": "stdio", "target": ""} for n in self.defs]
    def _add(self, name, scope, d): self.defs[name] = d
facade = types.SimpleNamespace(mcp=Claude(), mcp_codex=reg, journal=types.SimpleNamespace(add=lambda *a: notes.append(a)))
routes = {(r.path, next(iter(r.methods - {"HEAD"}))): r.endpoint for r in http_mcp.routes(facade, types.SimpleNamespace(v1=lambda fn, *_: fn))}
def api(method, name=None, body=None, **query):
    async def js(): return body
    rq = types.SimpleNamespace(json=js, query_params=query, path_params={"name": name} if name else {}, state=types.SimpleNamespace(actor="вікно"))
    r = asyncio.run(routes["/api/v1/mcp" + ("/{name:path}" if name else ""), method](rq)); return r.status_code, json.loads(r.body)
code, got = api("GET"); check("without an agent: Claude Code alone, as before", code == 200 and got["servers"] == [] and "codex" not in got)
code, got = api("GET", agent="codex"); check("Codex on request, and it says whose list it is", code == 200 and got["agent"] == "codex" and any(s["name"] == "gh" for s in got["servers"]))
check("an unknown agent is refused", api("GET", agent="z")[0] == 400)
code, got = api("POST", body={"agent": "both", "name": "two", "command": "x", "scope": "local"})
check("one form, both agents", code == 200 and "two" in facade.mcp.defs and Codex.user["two"] == {"command": "x", "args": []} and [n[3] for n in notes][-2:] == ["Додано сервер MCP «two»", "Додано сервер MCP «two» (Codex)"])
check("the answer has both lists", {"claude", "codex"} == set(got) and "two" in {s["name"] for s in got["claude"]["servers"]} & {s["name"] for s in got["codex"]["servers"]})
code, got = api("POST", body={"agent": "both", "name": "gh", "command": "x"})
check("the name is taken in one of them: added to none", code == 400 and got["error"] == "Codex: Сервер «gh» уже є." and "gh" not in facade.mcp.defs)
Codex.refuse = "Invalid configuration"; code, got = api("POST", body={"agent": "both", "name": "half", "command": "x"}); Codex.refuse = None
check("half done is said", code == 400 and "додано, а для Codex — ні" in got["error"] and "half" in facade.mcp.defs)
code, got = api("POST", "two", {"agent": "codex", "remove": True})
check("removed only from Codex", code == 200 and "two" not in Codex.user and "two" in facade.mcp.defs)
check("without `agent` it is Claude Code, as before", api("POST", body={"name": "old", "command": "x"})[0] == 200 and "old" not in Codex.user)
check("unknown agent", api("POST", "two", {"agent": "both", "remove": True})[0] == 400 and api("POST", body={"agent": "z"})[0] == 400)
n, k = facade.mcp.asked, len(procs)
api("POST", body={"agent": "claude", "name": "solo", "command": "x"}); check("a change of one agent does not touch the other, nor wait for the servers", len(procs) == k and facade.mcp.asked == n)
claude["fail"] = "немає зв'язку"; code, got = api("GET", refresh="1", agent="claude")
check("trouble is a field for the new window and a refusal for the old", code == 200 and got["error"] == "немає зв'язку" and api("GET", refresh="1") [0] == 502)
n = facade.mcp.asked; said(facade.mcp.list); check("a failure is not asked about again at once", facade.mcp.asked == n)
claude["fail"] = ""; old, facade.mcp._rows = facade.mcp._rows, lambda: [][1]; code, got = api("GET", refresh="1", agent="claude"); facade.mcp._rows = old
check("an unexpected answer is said too", code == 200 and "прочитати не вдалося" in got["error"] and i18n.tr(got["error"], "en").startswith("The list of Claude"))

# ---- сервер, що завис ----
Codex.hung = lambda s: s.kill(); got = reg.list(refresh=True)
check("no state: the servers are still shown and can be removed", {"tool", "gh"} <= {s["name"] for s in got["servers"]} and all(s["removable"] for s in got["servers"] if s["name"] == "gh") and "не сказав" in got["note"] and i18n.tr(got["note"], "en").startswith("Codex did not"))
check("…and a server that is off is still off", {s["name"]: s["state"] for s in got["servers"]}["off"] == "off")
go, inside = threading.Event(), threading.Event()
def hang(s): inside.set(); threading.Thread(target=lambda: (go.wait(10), s.put({"id": s_id[0], "result": STATUS})), daemon=True).start()
s_id, put = [None], Codex.write
def write(self, s): s_id[0] = json.loads(s).get("id") if "mcpServerStatus" in s else s_id[0]; return put(self, s)
Codex.write, Codex.hung = write, hang; res = []
ts = [threading.Thread(target=lambda: res.append(reg.list(refresh=True))) for _ in range(4)]; k = sum(1 for m_, _a in Codex.kinds if m_ == "mcpServerStatus/list")
[t.start() for t in ts]; inside.wait(5); time.sleep(0.2); t0 = time.time(); reg.remove("gh"); took = time.time() - t0
check("a server is removed while the state is being read", took < 3 and "gh" not in Codex.user and "gh" not in {s["name"] for s in reg.quick()["servers"]})
code, got = api("GET", agent="codex", quick="1"); check("the list is there at once, whatever the state is doing", code == 200 and "tool" in {s["name"] for s in got["servers"]})
go.set(); [t.join(10) for t in ts]
check("what was read before the change does not bring it back", len(res) == 4 and all("gh" not in {s["name"] for s in r["servers"]} for r in res))
check("requests that waited share one reading", sum(1 for m_, _a in Codex.kinds if m_ == "mcpServerStatus/list") - k <= 2); Codex.hung = None

# ---- решта ----
claude["fail"] = "біда"; check("an old window hears that the list did not come", api("POST", body={"name": "w1", "command": "x"}) == (400, {**api("GET", agent="claude")[1]})); claude["fail"] = ""
facade.mcp._rows = lambda: [{"name": n, "state": "ok", "status": "", "transport": "http", "target": ""} for n in ("claude.ai Notes", *facade.mcp.defs)]; facade.mcp.list(True)
facade.mcp._drop = lambda name, scope: facade.mcp.defs.pop(name); facade.mcp.remove("w1")
check("a server the file does not know stays after a change, the removed one goes", "claude.ai Notes" in (q := {s["name"] for s in facade.mcp.quick()["servers"]}) and "w1" not in q)
facade.mcp.list(); facade.mcp._drop = lambda *a: (_ for _ in ()).throw(m.McpError("x")); said(lambda: facade.mcp.remove("solo")); check("a failed change is not trusted to have changed nothing", facade.mcp._cache is None)
new = c.CodexMcp(log, cli, runner=runner); check("the first quick list reads the definitions", "tool" in {s["name"] for s in new.quick()["servers"]})
Codex.project = {"tool": {**Codex.user["tool"], "tool_timeout_sec": 5}}
check("a project that adds to the user's server does not take it over", {s["name"]: s for s in reg.list(refresh=True)["servers"]}["tool"]["removable"])
apart = c.CodexMcp(log, cli, runner=runner, own_login=False).list(); check("no sign-in button where it cannot work", not any(s["can_login"] for s in apart["servers"]) and apart["own_login"] is False)
en = i18n.localize({"servers": [{"login": {"ok": False, "text": "Сервер не підтримує входу через браузер."}}]}, "en")["servers"][0]["login"]["text"]
check("the outcome of a sign-in is translated in the answer", not re.search("[а-яіїєґ]", en, re.I))

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

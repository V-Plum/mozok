"""Тести реєстру сторонніх серверів MCP (AH-165): розбір виводу CLI, приховування секретів, зміни.
CLI замінено заступником, що веде «конфігурацію» в тимчасовому файлі тієї самої будови."""
import os, sys, json, logging, pathlib, tempfile, time
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import mcp_servers as m

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

LIST = """Checking MCP server health…

plugin:engineering:slack: https://mcp.slack.com/mcp (HTTP) - ! Needs authentication
plugin:engineering:datadog: https://mcp.datadoghq.com/v1/mcp?toolsets=all&key=SECRET1 (HTTP) - ! Needs authentication
plugin:design:google calendar:  (HTTP) - - Not configured
atlassian: https://mcp.atlassian.com/v2/mcp (HTTP) - ✔ Connected
znimok: C:\\Users\\X\\AppData\\Local\\Programs\\Znimok\\znimok.exe mcp - ✔ Connected
broken: cmd.exe /c echo - not - really - ✘ Failed to connect
old: http://10.0.0.5:9/sse (SSE) - ⏸ Pending approval
"""
rows = m.parse_list(LIST)
by = {r["name"]: r for r in rows}
check("all rows", len(rows) == 7)
check("plugin name with colons", by["plugin:engineering:slack"]["state"] == "auth" and by["plugin:engineering:slack"]["transport"] == "http")
check("name with space, empty target", by["plugin:design:google calendar"]["state"] == "off" and by["plugin:design:google calendar"]["target"] == "")
check("stdio path with colon", by["znimok"]["transport"] == "stdio" and by["znimok"]["target"].endswith("znimok.exe mcp") and by["znimok"]["state"] == "ok")
check("dashes in target", by["broken"]["state"] == "fail" and by["broken"]["target"] == "cmd.exe /c echo - not - really")
check("sse + pending", by["old"]["transport"] == "sse" and by["old"]["state"] == "pending")
check("safe url", m.safe_url("https://u:p@h/x?a=1&token=abc") == "https://***@h/x?a=***&token=***")
check("safe args", m.safe_args(["--port", "5", "--api-key", "S1", "--token=S2", "-v", "https://h/?k=S3"])
      == ["--port", "5", "--api-key", "***", "--token=***", "-v", "https://h/?k=***"])

# ---- заступник CLI ----
HERE = "C:/AIHome" if os.name == "nt" else "/srv/home"
tmp = pathlib.Path(tempfile.mkdtemp())
cfg = tmp / ".claude.json"
cfg.write_text(json.dumps({
    "mcpServers": {"atlassian": {"type": "http", "url": "https://mcp.atlassian.com/v2/mcp"},
                   "znimok": {"type": "stdio", "command": r"C:\Users\X\AppData\Local\Programs\Znimok\znimok.exe", "args": ["mcp"]},
                   "gh": {"type": "http", "url": "https://api.example.com/mcp?key=URLSECRET", "headers": {"Authorization": "Bearer HDRSECRET", "X-Org": "acme"}},
                   "tool": {"command": "node", "args": ["srv.js", "--token", "ARGSECRET"], "env": {"API_KEY": "ENVSECRET", "MODE": "x"}}},
    "projects": {HERE: {"mcpServers": {"aihome": {"type": "stdio", "command": "python", "args": ["mcp_server.py"]}}}}}), encoding="utf-8")
calls, fail_add = [], [None]
def runner(args, stdin, timeout):
    calls.append((list(args), stdin))
    d = json.loads(cfg.read_text(encoding="utf-8"))
    def store(scope): return d["mcpServers"] if scope == "user" else d["projects"][HERE]["mcpServers"]
    if args[0] == "list":
        lines = [f"{n}: x - ✔ Connected" for n in list(d["mcpServers"]) + list(d["projects"][HERE]["mcpServers"])]
        return 0, "Checking…\n\nplugin:p:srv: https://p/mcp (HTTP) - ! Needs authentication\n" + "\n".join(lines) + "\n", ""
    if args[0] == "add-json":
        scope, name = args[2], args[3]
        if args[4] != "-" or stdin is None: return 1, "", "json must come from stdin"
        if fail_add[0] and fail_add[0] in stdin: return 1, "", "Invalid configuration"
        if name in store(scope): return 1, "", f"MCP server {name} already exists in {scope} config"
        store(scope)[name] = json.loads(stdin)
    elif args[0] == "remove":
        name = args[1]; scope = args[3] if len(args) > 3 else "user"
        if name not in store(scope): return 1, "", f'No MCP server named "{name}" in {scope} scope'
        del store(scope)[name]
    elif args[0] == "logout": pass
    elif args[0] == "login":
        if args[1] == "gh": return 0, "Opening browser…\nAuthenticated with gh\n", ""
        return 1, "", "Server does not support OAuth"
    cfg.write_text(json.dumps(d), encoding="utf-8")
    return 0, "ok", ""
log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
reg = m.McpRegistry(log, cwd=os.path.normpath(HERE), exe="x", config_dir=str(tmp), runner=runner)
L = reg.list()
S = {s["name"]: s for s in L["servers"]}
check("list merges scopes", set(S) == {"atlassian", "znimok", "gh", "tool", "aihome", "plugin:p:srv"} and L["available"])
check("scopes", S["aihome"]["scope"] == "local" and S["gh"]["scope"] == "user" and S["plugin:p:srv"]["scope"] == "plugin")
check("plugin read-only, last", not S["plugin:p:srv"]["removable"] and not S["plugin:p:srv"]["editable"] and L["servers"][-1]["name"] == "plugin:p:srv")
blob = json.dumps(L, ensure_ascii=False)
check("no secret value leaves the core", not any(x in blob for x in ("URLSECRET", "HDRSECRET", "ARGSECRET", "ENVSECRET")))
check("names of env and headers are shown", S["tool"]["env"] == ["API_KEY", "MODE"] and S["gh"]["headers"] == ["Authorization", "X-Org"])
check("hidden flags", S["tool"]["args_hidden"] is True and S["gh"]["url_hidden"] is True and S["znimok"]["args_hidden"] is False)
check("stdio details", S["znimok"]["command"].endswith("znimok.exe") and S["znimok"]["args"] == ["mcp"] and S["znimok"]["can_login"] is False)
check("http can login", S["atlassian"]["can_login"] is True)
n = len(calls); reg.list(); check("cache", len(calls) == n)
reg.list(refresh=True); check("refresh", len(calls) == n + 1)

def raises(fn, part=""):
    try: fn(); return False
    except m.McpError as e: return part in str(e)
check("bad name", raises(lambda: reg.add({"name": "bad name!", "command": "x"}), "Назва"))
check("duplicate", raises(lambda: reg.add({"name": "znimok", "command": "x"}), "уже є"))
check("stdio needs command", raises(lambda: reg.add({"name": "a1", "transport": "stdio"}), "команду"))
check("http needs url", raises(lambda: reg.add({"name": "a1", "transport": "http", "url": "ftp://x"}), "http"))
check("bad env key", raises(lambda: reg.add({"name": "a1", "command": "x", "env": {"A B": "1"}}), "недопустима"))
check("empty new secret", raises(lambda: reg.add({"name": "a1", "command": "x", "env": {"K": ""}}), "вкажіть значення"))
check("bad scope", raises(lambda: reg.add({"name": "a1", "command": "x", "scope": "project"}), "область"))
reg.add({"name": "a1", "transport": "stdio", "command": '"C:\\Program Files\\x.exe"', "args": ["a b", "c"], "env": {"K": "V1"}})
d = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["a1"]
check("add stdio", d == {"type": "stdio", "command": r"C:\Program Files\x.exe", "args": ["a b", "c"], "env": {"K": "V1"}})
check("add goes through stdin", calls[-1][0] == ["add-json", "-s", "user", "a1", "-"] and "V1" in calls[-1][1])
reg.add({"name": "a2", "transport": "http", "url": "https://h/mcp", "headers": {"Authorization": "Bearer T"}, "scope": "local"})
check("add http local", json.loads(cfg.read_text(encoding="utf-8"))["projects"][HERE]["mcpServers"]["a2"]["headers"] == {"Authorization": "Bearer T"})
check("new server listed", "a1" in {s["name"] for s in reg.list()["servers"]})

# зміна: порожнє значення секрету = лишити старе; приховані аргументи й адреса не чіпаються
r = reg.update("tool", {"command": "node", "env": {"API_KEY": "", "MODE": "y", "NEW": "n"}})
d = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["tool"]
check("update keeps secret, hidden args", r["changed"] and d["env"] == {"API_KEY": "ENVSECRET", "MODE": "y", "NEW": "n"} and d["args"] == ["srv.js", "--token", "ARGSECRET"])
reg.update("tool", {"command": "node", "args": ["other.js"], "env": {"MODE": "y"}})
d = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["tool"]
check("update drops removed keys, replaces args", d["env"] == {"MODE": "y"} and d["args"] == ["other.js"])
reg.update("gh", {"headers": {"Authorization": "", "X-Org": "org2"}})
d = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["gh"]
check("update http keeps url and header secret", d["url"].endswith("key=URLSECRET") and d["headers"] == {"Authorization": "Bearer HDRSECRET", "X-Org": "org2"})
check("no change → nothing", reg.update("gh", {"headers": {"Authorization": "", "X-Org": "org2"}})["changed"] is False)
before = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["gh"]
fail_add[0] = "BADVALUE"
check("failed update restores the old record", raises(lambda: reg.update("gh", {"headers": {"X-Org": "BADVALUE"}}), "Invalid")
      and json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["gh"] == before)
fail_add[0] = None
check("plugin not editable", raises(lambda: reg.update("plugin:p:srv", {"url": "https://x"}), "змінити не можна"))
check("type switch needs full data", raises(lambda: reg.update("gh", {"transport": "stdio"}), "команду"))

reg.remove("a1"); check("remove", "a1" not in json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"] and calls[-1][0] == ["remove", "a1", "-s", "user"])
reg.remove("a2"); check("remove local", calls[-1][0] == ["remove", "a2", "-s", "local"])
check("plugin not removable", raises(lambda: reg.remove("plugin:p:srv"), "плагін"))
check("cli error text", raises(lambda: reg.remove("nope"), "No MCP server"))
st = reg.login("gh")
for _ in range(40):
    if st["done"]: break
    time.sleep(0.05)
check("login ok", st["ok"] is True and "Authenticated" in st["text"])
check("login state in list", {s["name"]: s for s in reg.list()["servers"]}["gh"]["login"]["ok"] is True)
st = reg.login("znimok")
for _ in range(40):
    if st["done"]: break
    time.sleep(0.05)
check("login error", st["ok"] is False and "OAuth" in st["text"])
check("login unknown", raises(lambda: reg.login("ghost"), "немає"))
none = m.McpRegistry(log, exe=None, config_dir=str(tmp)); none.exe = lambda: None
check("no CLI → not available", none.list()["available"] is False)
print(f"{ok} ok, {fail} fail")

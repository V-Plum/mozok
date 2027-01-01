"""Власні ролі агентів (AH-302): опис, що лише звужує, кожен рубіж, печатка файла, зміна й вилучення, маршрути вікна."""
import json, logging, pathlib, subprocess, sys, tempfile, threading, time, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_gateway as gw, agent_guard as g, agent_roles as ro, agents, chats as ch, errands as er, i18n, mcp_http as mh, own_roles as own, paths, role_store as rs, seal as sl

ok = fail = 0
def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond: print("FAIL", name)
def refused(fn, *a, part="", **k):
    try: fn(*a, **k); return False
    except rs.RoleError as e: return part in str(e)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
tmp = pathlib.Path(tempfile.mkdtemp()); cwd = tempfile.mkdtemp()
class Journal:
    def __init__(s): s.rows = []
    def add(s, who, action, good, text, *_a, **_k): s.rows.append((action, good, text))
class Ring:
    def __init__(s): s.d, s.down = {}, False
    def get_password(s, a, b):
        if s.down: raise RuntimeError("down")
        return s.d.get((a, b))
    def set_password(s, a, b, v):
        if s.down: raise RuntimeError("down")
        s.d[(a, b)] = v
def facade(): return types.SimpleNamespace(journal=Journal(), chats=None, errands=None, agents_on=True, web=None, agents=None, lifecycle=types.SimpleNamespace(closing=None),
                                           telegram=None, config=types.SimpleNamespace(get=lambda k, d=None: d, set=lambda k, v: None))
BASE = {"title": "Світло", "note": "нотатка", "text": "Лише вітальня.\n\"Цитата\" & %PATH%", "areas": {"home": "act", "network": "read"}, "cli": ["files"], "ask": False}

# ---- опис ----
areas = {k: own.area_of(k) for k in gw.TOOLS}
check("every Mozok tool belongs to an area or is always there: a new one needs a decision", not [k for k, a in areas.items() if not a and k not in own.ALWAYS] or print([k for k, a in areas.items() if not a and k not in own.ALWAYS]))
check("…and to one area only", all(sum(any(k == n or n.endswith("_") and k.startswith(n) for n in names) for _t, _n, names in own.AREAS.values()) <= 1 for k in gw.TOOLS))
check("no area names a tool that does not exist", all(any(k == n or n.endswith("_") and k.startswith(n) for k in gw.TOOLS) for _t, _n, names in own.AREAS.values() for n in names) or print([n for _t, _n, names in own.AREAS.values() for n in names if not any(k == n or n.endswith("_") and k.startswith(n) for k in gw.TOOLS)]))
check("what is always there changes nothing", all(gw.TOOLS[k].get("read") or k == "dry_run" for k in own.ALWAYS))
f = facade(); S = rs.RoleStore(f, log, path=tmp / "a.json")
for name, change in {"no title": {"title": " "}, "long title": {"title": "x" * 41}, "two lines in a title": {"title": "а\nб"}, "title not text": {"title": 5}, "unknown area": {"areas": {"garage": "act"}},
                     "unknown level": {"areas": {"home": "all"}}, "areas not a table": {"areas": ["home"]}, "unknown tool": {"cli": ["root"]}, "odd tool": {"cli": [["files"]]}, "nothing at all": {"areas": {"home": ""}, "cli": []},
                     "half a surrogate": {"text": "\ud800"}, "a built-in name": {"title": "наглядач"}}.items():
    check(f"refused: {name}", refused(S.save, {**BASE, **change}))
r = S.save(BASE); R = r["id"]
check("saved with an id of its own; foreign fields do not stay", own.ID.fullmatch(R) and "x" not in S.save({**BASE, "title": "Друга", "x": 1}))
check("the same name twice", refused(S.save, {**BASE, "title": "світло"}, part="вже є"))
check("editing includes reading; asking is the default", (lambda x: x["cli"] == ["files", "edit"] and x["ask"] is True)(rs.clean({**BASE, "cli": ["edit"], "ask": None})))
check("the file is read back", [x["id"] for x in rs.RoleStore(facade(), log, path=tmp / "a.json").describe()["own_roles"]] == [x["id"] for x in S.describe()["own_roles"]])

# ---- що роль має: за id у ядрі й за назвою у хуку ----
W = ro.wire(R); READ = {k for k, v in gw.TOOLS.items() if v.get("read")}
check("the name for the hook is one safe word and carries no words of the owner's text", W.startswith("own_") and W.replace("_", "").replace("-", "").isalnum() and W.isascii() and ro.get(W)["cli"] == ro.get(R)["cli"] and not own.find(W).get("text"))
names = {t["name"].removeprefix("mozok_") for t in mh.tool_list(R)}
want = {k for k in gw.TOOLS if k in own.ALWAYS or areas[k] == "home" or areas[k] == "network" and k in READ}
check("the list of tools: areas with their levels and nothing else", names - {"approval_wait"} == want and "ha_call" in names and not names & {"journal", "restart", "net_client_pin", "board_list"})
check("the same by the name", all((ro.tool_refusal(W, k, k in READ) is None) == (k in want) for k in gw.TOOLS))
check("a name with a definition is not a role one can choose", not ro.known(W) and ro.role_of({"role": W}) == "?" and ro.known(R))
bad = [W[:-4], W + "!", "own_", "own_e30", "own-00000000", own._WIRE + own.base64.urlsafe_b64encode(b'{"title":"x","areas":{"home":"act","zzz":"act"},"cli":[],"ask":false}').decode().rstrip("=")]
check("a damaged or unknown one allows nothing", all(ro.get(b) is None and ro.cli_refusal(b, "Read") and ro.tool_refusal(b, "state", True) and ro.asks_always(b) for b in bad))
check("the CLI list", ro.tools_arg(R)[1].split(",") == sorted({*ro._READ, *ro._OWN, "Skill"}) and ro.reads_files(R) and set(ro._EDIT + ro._REACH) <= set(ro.permissions(R)["deny"]))
ask = S.save({**BASE, "title": "Питає", "cli": ["files", "shell"], "ask": True})["id"]; p = ro.permissions(ask)
check("a role that asks: commands ask, the rest is denied", {"Bash", "PowerShell"} <= set(p["ask"]) and {"Write", "WebFetch", "Agent"} <= set(p["deny"]) and not set(p["ask"]) & set(p["deny"]) and ro.cli_asks(ask, "Bash") and not ro.cli_asks(R, "Bash"))

ran = []
class Rules:
    def has(self, key, errand=False): return True
    def temporary(self, key): return False
G = gw.AgentGateway(f, log, approvals=gw.Approvals(tmp / "ap.json"), rules=Rules())
G._plan = lambda tool, args: (args, "confirm", "Т", "Ц", "с"); G._perform = lambda tool, clean, *a, **k: ran.append(tool) or "зроблено"
G._read = lambda tool, args, actor="": {"read": tool}; G._rule = lambda tool, clean, title, target: {"key": tool, "title": title, "target": target}; G._effects = lambda *a: []
def no(tool, role, args=None):
    try: G.call(tool, args or {}, "x", role=role); return False
    except gw.GatewayError as e: return "Роль" in str(e)
check("the gateway: an area one may change, one only to read, one not given", G.call("ha_call", {}, "x", role=R)["status"] == "ok" and ran == ["ha_call"] and no("net_client_pin", R) and G.call("net_overview", {}, "x", role=R)["status"] == "ok" and no("journal", R) and no("dry_run", R, {"tool": "restart", "args": {}}))
ran.clear(); check("a role that asks: a standing permission does not help", G.call("ha_call", {}, "x", role=ask)["status"] == "approval_required" and not ran and G.approvals.pending()[0].get("rule") is None)

def hook(role, tool, inp=None):
    p = subprocess.run([sys.executable, g.__file__, str(paths.STATE), "--role", role], input=json.dumps({"tool_name": tool, "tool_input": inp or {}, "cwd": cwd}).encode(), capture_output=True)
    return p.returncode, b'"ask"' in p.stdout
a_file = {"file_path": str(pathlib.Path(cwd) / "a.txt")}
check("hook: reads, does not write or run", [hook(W, *x)[0] for x in (("Read", a_file), ("Write", {**a_file, "content": ""}), ("Bash", {"command": "ls"}), ("mcp__other__do",))] == [0, 2, 2, 2])
check("hook: asks about a command; the bare id or a damaged name — nothing at all", hook(ro.wire(ask), "Bash", {"command": "ls"}) == (0, True) and hook(R, "Read", a_file)[0] == 2 and hook(bad[0], "Read", a_file)[0] == 2)
check("hook: the file of roles is closed to agents", hook(W, "Read", {"file_path": str(paths.STATE / "agent_roles.json")})[0] == 2)

# ---- розмова ----
reg = f.chats = ch.ChatRegistry(log, state=pathlib.Path(tempfile.mkdtemp()), exe=lambda: "claude")
c = reg.create("Огляд", cwd, role=R, snapshot=True); a = c.argv(); words = pathlib.Path(a[a.index("--append-system-prompt-file") + 1])
check("the owner's words go in a file, whatever characters they have", BASE["text"] in words.read_text(encoding="utf-8") and "--append-system-prompt" not in a and not any("%PATH%" in x for x in a))
cfg = json.loads(pathlib.Path(a[a.index("--settings") + 1]).read_text(encoding="utf-8"))
check("the hook gets the whole definition, the home is given for its area", W in cfg["hooks"]["PreToolUse"][0]["hooks"][0]["command"] and c.meta["snapshot"] is True and "--strict-mcp-config" in a)
net = S.save({**BASE, "title": "Роутер", "areas": {"network": "act"}, "cli": []})["id"]
check("…and not without it", "snapshot" not in reg.create("м", cwd, role=net, snapshot=True).meta)
said = []
c.alive, c.stop = (lambda: True), (lambda *x, **k: said.append(x)); c.__class__ = type("C", (c.__class__,), {"busy": property(lambda s: s._b)}); c._b = True
check("a working chat holds its role", refused(S.save, {**BASE, "id": R, "areas": {"home": "read"}}, part="«Огляд»") and own.find(R)["areas"]["home"] == "act")
c._b = False; S.save(dict(BASE, id=R)); same = not said; S.save({**BASE, "id": R, "areas": {"home": "read"}})
check("an idle one is stopped, to start with the new role; saving without a change touches nobody", same and len(said) == 1 and "ha_call" not in {t["name"].removeprefix("mozok_") for t in mh.tool_list(R)} and ro.wire(R) != W)
e = f.errands = er.Errands(f, log, path=tmp / "e.json"); row = e.save({"title": "Ніч", "prompt": "п", "daily": "07:00", "cwd": cwd, "role": ask}, "ui")
check("a role in use cannot be removed: by a chat, by an errand", refused(S.remove, R, part="розмов — 1") and refused(S.remove, ask, part="доручень — 1") and [x["used"] for x in S.describe()["own_roles"] if x["id"] == ask] == [{"chats": 0, "errands": 1}])
del c.stop, c.alive; c.__class__ = c.__class__.__mro__[1]; reg.close(c.meta["id"]); check("closing the chat takes the words away", not words.exists())
check("a free one can", S.remove(R) == "Світло" and not ro.known(R) and refused(S.remove, R, part="немає") and refused(S.save, dict(BASE, id=R), part="немає"))

# ---- печатка ----
def home(name):
    d = tmp / name; d.mkdir(); ring = Ring()
    return d / "r.json", ring, lambda: sl.Seal(None, lambda: ring, "T", home=str(d))
def start(path, seal): x = facade(); return rs.RoleStore(x, log, path=path, seal=seal), x
path, ring, seal = home("s1"); A, _ = start(path, seal()); rid = A.save({**BASE, "areas": {"home": "read"}})["id"]
B, x = start(path, seal()); check("its own file works after a restart", ro.known(rid) and not B.problem and not x.journal.rows)
path.write_text(path.read_text(encoding="utf-8").replace('"read"', '"act"'), encoding="utf-8"); B, x = start(path, seal())
check("a role widened in the file works no more, nor does any other; the journal says so", not own.listed() and B.describe()["changed"] and x.journal.rows[0][:2] == ("roles.unsigned", False) and refused(B.save, BASE, part="не через Mozok"))
B.accept(); check("the owner starts the list over", not B.describe()["detail"] and B.save(BASE) and start(path, seal())[0].describe()["own_roles"][0]["title"] == "Світло")
path.unlink(); check("a file that vanished is not an empty list", start(path, seal())[0].describe()["changed"])
path, ring, seal = home("s2"); path.write_text(json.dumps([dict(rs.clean(BASE), id="own-0000000a")]), encoding="utf-8")
check("roles in a file nobody ever sealed", start(path, seal())[0].describe()["changed"] and not own.listed())
path, ring, seal = home("s3"); rid = start(path, seal())[0].save(BASE)["id"]
slow, rs.EVERY = rs.EVERY, 0.05
ring.down = True; B, _ = start(path, seal()); quiet = not ro.known(rid) and B.describe()["detail"] == rs.SILENT and refused(B.save, {**BASE, "title": "Інша"}); ring.down = False; B.seal._at = -1e9
for _ in range(100):
    if ro.known(rid): break
    time.sleep(0.05)
check("a silent store: nothing works until it answers, then by itself", quiet and ro.known(rid) and not B.problem); rs.EVERY = slow
ring.down = True; check("the store went silent while working: the change is not kept", refused(B.save, {**BASE, "title": "Інша"}) and len(own.listed()) == 1)
ring.down = False; path, ring, seal = home("s4"); path.write_text("{", encoding="utf-8"); check("an unreadable file", start(path, seal())[0].describe()["changed"])

# ---- маршрути ----
from starlette.testclient import TestClient
from aihome_cc.adapters import http_api
f = facade(); f.roles = rs.RoleStore(f, log, path=tmp / "h.json"); H = {"Authorization": "Bearer " + "T" * 40}
api = TestClient(http_api.build_app(f, "T" * 40), base_url="http://127.0.0.1:8787"); url = "/api/v1/roles"
post = lambda body: api.post(url, json=body, headers=H)      # noqa: E731
check("the routes need the key", api.get(url).status_code == 401 and api.post(url, json={"save": BASE}).status_code == 401)
got = post({"save": {**BASE, "title": "Мережа"}}); rows = got.json()["own_roles"]
check("saving answers with the list and writes to the journal", got.status_code == 200 and rows[0]["title"] == "Мережа" and ("roles.save", True, "Роль агентів «Мережа»: збережено") in f.journal.rows)
en = api.get(url, headers={**H, "X-Mozok-Lang": "en", "Accept-Language": "en"}).json(); loc = i18n.localize(f.roles.describe(), "en")
check("in English: areas are translated, the owner's words are not", loc["areas"][0]["title"] == "Home" and loc["own_roles"][0]["title"] == "Мережа" and "own_roles" in en)
cyr = lambda s: any("а" <= ch_ <= "я" for ch_ in s.lower())      # noqa: E731
check("every word of the window has English", not [v for k in ("areas", "cli", "builtin") for r in loc[k] for v in (r["title"], r["note"]) if cyr(v)] and not [s for s in (rs.CHANGED, rs.SILENT, "Дайте ролі назву.", "Назва: не більше 40 знаків.", "Роль агентів «Х»: вилучено".replace("Х", "X")) if cyr(i18n.tr(s, "en"))])
check("a bad role, a bad body, an unknown action — 400 with a reason", all(post(b).status_code == 400 and post(b).json()["error"] for b in ({"save": {"title": ""}}, [], {"remove": 5}, {"accept": "так"}, {"remove": "own-00000000"})))
check("removing", post({"remove": rows[0]["id"]}).json()["own_roles"] == [] and f.journal.rows[-1][0] == "roles.remove")
f.agents_on = False; check("agents are switched off: no changes", post({"save": BASE}).status_code in (403, 404, 409) and not own.listed())
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

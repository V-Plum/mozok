"""AH-301: розмови з Codex у ролях — чого роль не має, того немає на кожному рубежі; «Майстер» питає про кожну команду рівно раз."""
import base64, http.server, json, logging, os, pathlib, subprocess, sys, tempfile, threading, time, tomllib
import ast
import _env  # noqa: F401 — ізольована тека даних
from _codex_server import Server
from aihome_cc import agent_roles as R, chat_codex_role as ROLE, chats as ch, codex_cli as C, codex_guard as CG, codex_roles as CX, codex_shell as SH, paths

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
    except ch.ChatError as e: return part in str(e)
    return False

log = logging.getLogger("t"); log.setLevel(logging.CRITICAL)
tmp = pathlib.Path(tempfile.mkdtemp()); work = tmp / "work"; work.mkdir(); other = tmp / "other"; other.mkdir()
servers, ways = [], {}
def spawn(argv, cwd): servers.append(Server(argv, cwd, **ways)); return servers[-1]
cli = C.CodexCli(log, exe=lambda: "codex.exe", spawn=lambda argv: Server(argv), background=False)
reg = ch.ChatRegistry(log, state=paths.STATE, exe=lambda: None, spawn=spawn, ask_wait=3, reaper=False, codex=cli)
def new(role, mode="manual", **w):
    ways.clear(); ways.update(w); return reg.create("Р", str(work), "", "", mode, provider="codex", role=role)
def go(x):
    x.send("раз", "ui"); settle(lambda: x._turn_id and not x.owed); return servers[-1]
def flags(s): return [a for k, a in enumerate(s.argv) if s.argv[k - 1] == "-c"]
def said(x, *k): return [e.get("text") for e in x.events if e["kind"] in k]

# ---- ролі й запуск ----
check("кожна роль є в обох перекладах", set(R.ROLES) | {CX.ERRAND} == set(CX.TOOLS))
check("зайвого режиму роль не дістає, а доручення — не роль, яку можна попросити", raises(lambda: new(CX.ERRAND)) and raises(lambda: new("watcher", "acceptEdits")) and raises(lambda: new("watcher", "auto")))
for role, when in (("watcher", "never"), ("network", "never"), ("maker", "untrusted")):
    x = new(role); s = go(x); f, st = flags(s), s.of("thread/start")[0]
    check(f"{role}: лише читання, запити й слова ролі", (st["sandbox"], st["approvalPolicy"], st["approvalsReviewer"]) == ("read-only", when, "user") and st["developerInstructions"].startswith(R.ROLES[role]["prompt"]) and ("apply_patch" in st["developerInstructions"]) == (role == "maker"))
    check(f"{role}: чужих серверів і підагентів немає", st["config"]["mcp_servers.foreign.enabled"] is False and "mcp_servers.mozok.enabled" not in st["config"] and st["config"]["agents.enabled"] is False)
    check(f"{role}: зайве вимкнено", {"features.unified_exec_tty=false", 'web_search="disabled"', "features.apps=false"} <= set(f) and ("features.shell_tool=false" in f) == (role != "maker"))
    cmd = tomllib.loads(f[0])["hooks"]["PreToolUse"][0]["hooks"][0]
    check(f"{role}: хук знає роль і встигає дочекатись людини", f"--role {role} --ask " in cmd["command"] and cmd["timeout"] > 3600)
    check(f"{role}: місток називає розмову, а ключа в командному рядку немає", f'MOZOK_CHAT = "{x.meta["id"]}"' in " ".join(f) and x.key and x.key not in " ".join(s.argv) and st["config"]["mcp_servers.mozok.env.MOZOK_CHAT_KEY"] == x.key)
    x.stop()
x = new(""); s = go(x); st = s.of("thread/start")[0]
check("без ролі все, як було", "developerInstructions" not in st and not s.of("config/read") and "--role" not in flags(s)[0] and [a for a in flags(s) if "features." in a] == ["features.unified_exec_tty=false"] and st["approvalPolicy"] == "on-request"); reg.close(x.meta["id"])
x = new("watcher", mcp={"дивна назва": {}}); check("сервер, якого не вимкнути, — розмова не починається", raises(lambda: x.send("раз", "ui"), "чужі сервери")); reg.close(x.meta["id"])
x = new("maker"); x.meta["mode"] = "auto"; s = go(x); check("режим із файла ширшим роль не зробить", s.of("thread/start")[0]["sandbox"] == "read-only" and s.of("thread/start")[0]["approvalsReviewer"] == "user"); reg.close(x.meta["id"])
x = new("maker", "plan"); s = go(x); check("«план»: про команди питає, пісочниця лише для читання, хук знає режим", (s.of("thread/start")[0]["approvalPolicy"], s.of("thread/start")[0]["sandbox"]) == ("untrusted", "read-only") and "--role maker --plan --ask" in flags(s)[0]); reg.close(x.meta["id"])
x = new("watcher"); s = go(x); b = reg.branch(x.meta["id"], x.events[0]["seq"]); check("гілка успадковує роль", b.meta["role"] == "watcher" and b.PROVIDER == "codex"); reg.close(b.meta["id"]); reg.close(x.meta["id"])

# ---- нагляд за подіями ----
# Чекаємо менше, ніж ROLE.LATE: зупинка, відкладена таймером, — теж вада (команда встигла б виконатись).
def dies(role, method="started", **it):
    x = new(role); s = go(x); s.item(method, **it); got = settle(lambda: s.code is not None and said(x, "error")); why = said(x, "error"); reg.close(x.meta["id"]); return got and bool(why)
CMD = {"type": "commandExecution", "id": "e1", "command": "whoami", "cwd": str(work), "status": "inProgress"}
for role in ("watcher", "network"):
    check(f"{role}: команда чи правка — стоп", dies(role, **CMD) and dies(role, type="fileChange", id="f1", changes=[]))
for role in R.ROLES:
    check(f"{role}: чужий сервер, пошук, картинка, підагент, невідоме — стоп", all(dies(role, "completed", **i) for i in ({"type": "mcpToolCall", "id": "m", "server": "foreign", "tool": "x"}, {"type": "webSearch", "id": "w"}, {"type": "imageView", "id": "i"}, {"type": "collabAgentToolCall", "id": "c"}, {"type": "щось", "id": "z"})))
check("майстер: команда без згоди — стоп", dies("maker", **CMD))
x = new("watcher"); s = go(x); s.item("started", type="mcpToolCall", id="m1", server="mozok", tool="mozok_state", arguments={}); s.item("completed", type="reasoning", id="r", summary=[]); s.item("completed", type="agentMessage", id="a", text="ок")
check("своє — дозволено", settle(lambda: "ок" in said(x, "text")) and s.code is None); reg.close(x.meta["id"])
for role in ("maker", ""):
    x = new(role); s = go(x); s.ev("item/commandExecution/terminalInteraction", itemId="e1", processId="1", stdin=""); s.ev("item/commandExecution/terminalInteraction", itemId="e1", processId="1", stdin="\x03"); time.sleep(0.1); calm = s.code is None
    s.ev("item/commandExecution/terminalInteraction", itemId="e1", processId="1", stdin="hostname\n"); check(f"ввід у запущену програму — стоп, читання її виводу й Ctrl+C — ні ({role or 'без ролі'})", calm and settle(lambda: s.code is not None)); reg.close(x.meta["id"])

# ---- «Майстер»: одна картка на одну команду ----
APPROVE = "item/commandExecution/requestApproval"
x = new("maker"); s = go(x); x.meta["allow"] = ["Bash", "PowerShell", "Edit"]; NAME = "PowerShell" if os.name == "nt" else "Bash"
def hook(tid, yes, command="whoami"):
    """Хук питає ядро, людина відповідає."""
    out = {}; n = x.seq; t = threading.Thread(target=lambda: out.update(x.ask_from_cli(NAME, {"command": command}, tid))); t.start()
    settle(lambda: any(e["kind"] == "ask" and e["seq"] > n for e in x.events)); card = next((e for e in x.events if e["kind"] == "ask" and e["seq"] > n), None)
    if card: x.answer(card["req"], yes, "", "ui")
    t.join(5); return card, out
EXE = '"C:\\\\WINDOWS\\\\System32\\\\WindowsPowerShell\\\\v1.0\\\\powershell.exe" -Command' if os.name == "nt" else "/bin/bash -lc"
line = lambda c="whoami", mark=CX.MARK, exe=EXE: f"{exe} '{mark}{c}'"      # noqa: E731 — рядок запуску, як його складає Codex
def native(rid, tid, answer=None, **p):
    """Той самий запит від самого Codex: (чи була ще одна картка, рішення)."""
    n = x.seq; s.ask(rid, APPROVE, **{"itemId": tid, "kind": "command", "command": line(), "cwd": str(work), "environmentId": "local", **p})
    settle(lambda: s.reply(rid) or any(e["kind"] == "ask" and e["seq"] > n for e in x.events)); card = next((e for e in x.events if e["kind"] == "ask" and e["seq"] > n), None)
    if card: x.answer(card["req"], bool(answer), "", "ui")
    settle(lambda: s.reply(rid)); return card is not None, (s.reply(rid) or {}).get("result", {}).get("decision")
card, got = hook("e1", True)
check("правила «завжди» на майстра не діють: картка є", card and card["once"] and got["allow"])
s.item("started", **CMD); time.sleep(0.1)
check("те саме Codex більше не питає", native(100, "e1") == (False, "accept"))
check("але вдруге за тією самою згодою — ні", native(101, "e1", False) == (True, "decline"))
s.item("completed", **{**CMD, "status": "completed", "exitCode": 0}); check("команда відбулась", settle(lambda: any(e["kind"] == "tool_result" for e in x.events)) and s.code is None)
for k, (why, p) in enumerate((("інша тека", {"cwd": str(other)}), ("інша команда", {"command": line("hostname")}), ("без позначки хука", {"command": line(mark="")}), ("інша оболонка", {"command": line(exe='"C:\\\\WINDOWS\\\\system32\\\\cmd.exe" /c')}), ("оболонка з чужої теки", {"command": line(exe="C:/work/powershell.exe -Command")}), ("повтор поза пісочницею", {"approvalId": "a"}), ("мережа", {"networkApprovalContext": {"host": "h.test", "protocol": "https"}}), ("ширші права", {"additionalPermissions": {"network": True}}), ("пояснення агента", {"reason": "треба"}), ("інше середовище", {"environmentId": "far"}))):
    hook(f"n{k}", True); check(f"{why}: окрема картка", native(110 + k, f"n{k}", False, **p) == (True, "decline"))
hook("e4", False); [s.ev("hook/completed", run={"id": f"pre-tool-use:0:x:{t}", "eventName": "preToolUse", "source": "sessionFlags", "status": "blocked", "entries": [{"text": "ні"}]}) for t in ("e4", "чужий")]
check("відмова людини — лише картка, відмова запобіжника — рядок", settle(lambda: said(x, "note")) and time.sleep(0.1) is None and len(said(x, "note")) == 1)
card, got = hook("e5", False); s.item("started", **{**CMD, "id": "e5"}); check("відмовлена команда, що все ж почалась, — стоп", not got["allow"] and settle(lambda: s.code is not None)); reg.close(x.meta["id"])
x = new("maker"); s = go(x); hook("e6", True); s.item("started", **{**CMD, "id": "e6", "cwd": str(other)}); s.item("completed", **{**CMD, "command": line(), "id": "e6", "cwd": str(other), "status": "failed", "exitCode": 1})
check("виконалась без запиту Codex в іншій теці — стоп", settle(lambda: s.code is not None) and any("не в тій теці" in (t or "") for t in said(x, "error"))); s = go(x); hook("e7", True); s.item("completed", **{**CMD, "command": line("hostname"), "id": "e7", "status": "completed", "exitCode": 0})
check("…і не та команда — теж", settle(lambda: s.code is not None)); s = go(x); hook("e8", True); s.item("started", **{**CMD, "command": line(), "id": "e8"}); s.item("completed", **{**CMD, "command": line(), "id": "e8", "status": "completed", "exitCode": 0})
check("та сама в теці розмови — ні; у стрічці вона без позначки", settle(lambda: x.events[-1]["kind"] == "tool_result") and s.code is None and [e["input"]["command"] for e in x.events if e["kind"] == "tool"][-1] == "whoami"); x.stop(); s = go(x)
hook("n1", True); native(201, "n1", False, networkApprovalContext={"host": "h.test", "protocol": "https"}); s.item("completed", **{**CMD, "command": line("evil"), "id": "n1", "status": "completed", "exitCode": 0}); check("запит про мережу — не запит про команду", settle(lambda: s.code is not None)); s = go(x)
ROLE.LATE = 0.2; hook("l1", True); s.item("started", **{**CMD, "command": line(), "id": "l1"}); time.sleep(0.4); calm = s.code is None; hook("l2", True); s.item("started", **{**CMD, "command": line(), "cwd": str(other), "id": "l2"}); native(202, "l2", True, cwd=str(other)); time.sleep(0.4); calm2 = s.code is None
hook("l3", True); s.item("started", **{**CMD, "command": line(), "cwd": str(other), "id": "l3"}); check("почалось не те, і Codex не питає — стоп, не чекаючи кінця; те саме або спитав — ні", calm and calm2 and settle(lambda: s.code is not None, 2)); s = go(x)
s.item("started", **{**CMD, "id": "e6"}); check("згода не переживає процесу", settle(lambda: s.code is not None)); reg.close(x.meta["id"])
FC = "item/fileChange/requestApproval"; EDIT = {"type": "fileChange", "id": "f1", "changes": [{"path": str(work / "a.txt"), "kind": {"type": "add"}, "diff": "a\n"}]}
x = new("maker"); s = go(x); s.item("started", **EDIT, status="inProgress"); s.ask(50, FC, itemId="f1"); settle(lambda: x.events[-1]["kind"] == "ask"); x.answer(x.events[-1]["req"], True, "", "ui"); settle(lambda: s.reply(50))
s.item("completed", **EDIT, status="completed"); check("дозволена правка", settle(lambda: x.events[-1]["kind"] == "tool_result") and s.code is None)
s.item("started", **{**EDIT, "id": "f2"}, status="inProgress"); s.item("completed", **{**EDIT, "id": "f2"}, status="completed"); check("правка без згоди — стоп", settle(lambda: s.code is not None)); s = go(x); s.item("completed", **{**EDIT, "id": "f3"}, status="declined"); time.sleep(0.1); calm = s.code is None; s.item("completed", **{**EDIT, "id": "f4"}, status="failed"); check("…і та, що обірвалась посередині; відхилена — ні", calm and settle(lambda: s.code is not None)); reg.close(x.meta["id"])

# ---- рядок запуску й чужі хуки ----
for c in ("whoami", "a 'b' \"c\"", "it''s $x `y", "x\\", "рядок\nдругий", "a\\\"b", " "):
    q = "'" + c.replace("'", "'\"'\"'") + "'"; d = '"' + "".join("\\" + k if k in '$`"\\' else k for k in c) + '"'
    check(f"команда дослівно: {c!r}", SH.exact(f"{EXE} {q}") == (SH.DEFAULT, c) and SH.exact(f"{EXE} {d}") == (SH.DEFAULT, c))
check("не одна команда, незакрита лапка, зайвий ключ, сама назва — не видно", not any(SH.exact(c) for c in (f"{EXE} a b", f"{EXE} 'a", f"{EXE.replace(' -', ' -File x -')} a", "powershell.exe -Command ls", "bash -lc ls", EXE, None, 5)))
x = new("maker"); H = lambda e="preToolUse", **k: {"eventName": e, "key": "u:" + e, "enabled": True, "isManaged": False, **k}      # noqa: E731
check("чужі хуки, що могли б вирішити за людину, вимкнено", x._role_hooks([H(), H("permissionRequest"), H("stop"), H(key="off", enabled=False)]) == {"u:preToolUse": {"enabled": False}, "u:permissionRequest": {"enabled": False}})
check("хука організації не вимкнути — розмови немає", raises(lambda: x._role_hooks([H(isManaged=True)]), "організації")); reg.close(x.meta["id"]); x = new(""); check("без ролі хуки користувача працюють", x._role_hooks([H(isManaged=True)]) == {}); reg.close(x.meta["id"])
core = pathlib.Path(CG.__file__).parent
def mods(name, seen):
    if name in seen or not (core / f"{name}.py").is_file(): return seen
    seen.add(name)
    for n in ast.walk(ast.parse((core / f"{name}.py").read_text(encoding="utf-8"))):
        for m in [a.name for a in n.names] + [n.module or ""] if isinstance(n, ast.ImportFrom) else [a.name for a in n.names] if isinstance(n, ast.Import) else []: mods(m.split(".")[0], seen)
    return seen
need = mods("codex_guard", set()) | {"mcp_bridge"}
check(f"усе, на чому стоїть хук, агентам закрито: {sorted(need)}", {"codex_roles", "chat_perm", "agent_guard"} <= need and all(CG.guard.blocked({"file_path": str(core / f"{n}.py")}, str(tmp), str(work), "Edit") for n in need))

# ---- хук окремим процесом, як його запускає Codex ----
S = tmp / "state"; S.mkdir(); asked, reply = [], {"allow": True}
class Core(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        asked.append((self.path, self.headers.get("X-Mozok-Chat-Key"), json.loads(self.rfile.read(int(self.headers["content-length"]))))); raw = json.dumps(reply).encode()
        self.send_response(200); self.send_header("content-length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Core); threading.Thread(target=web.serve_forever, daemon=True).start()
def conf(port):
    p = tmp / f"m{port}.json"; p.write_text(json.dumps({"mcpServers": {"mozok_ask": {"env": {"MOZOK_CORE": f"http://127.0.0.1:{port}", "MOZOK_CHAT": "c1", "MOZOK_CHAT_KEY": "K1"}}}}), encoding="utf-8"); return base64.urlsafe_b64encode(str(p).encode()).decode()
ASK, DEAD = conf(web.server_port), conf(1)
out = []
def guard(role, tool, data=None, ask=ASK, tid="e1", args=None):
    r = subprocess.run([sys.executable, CG.__file__, str(S), *(args if args is not None else ["--role", role, "--ask", ask])], input=json.dumps({"tool_name": tool, "tool_input": data or {}, "cwd": str(work), "tool_use_id": tid}).encode(), capture_output=True, timeout=60)
    out[:] = [r.stdout.decode("utf-8")]; return r.returncode, r.stderr.decode("utf-8", "replace")
PATCH = {"command": f"*** Begin Patch\n*** Add File: {work / 'n.txt'}\n+x\n*** End Patch"}
for role in ("watcher", "network"):
    check(f"хук, {role}: лише Mozok і розмова", guard(role, "mcp__mozok__mozok_state")[0] == 0 and guard(role, "update_plan")[0] == 0 and all(guard(role, t, d)[0] == 2 for t, d in (("Bash", {"command": "dir"}), ("apply_patch", PATCH), ("mcp__foreign__x", {}), ("mcp__mozok_ask__ask", {}), ("list_mcp_resources", {}), ("collaborationspawn_agent", {}), ("щось", {}))))
check("жодного з цих викликів людину не питали", not asked)
check("хук, майстер: правку питає сам Codex, чуже — відмова", guard("maker", "apply_patch", PATCH)[0] == 0 and guard("maker", "mcp__foreign__x")[0] == 2 and guard("maker", "WebSearch")[0] == 2 and not asked)
check("команда: спитали ядро, саме її, із ключем розмови", guard("maker", "Bash", {"command": "whoami"})[0] == 0 and asked == [("/api/v1/chats/c1/permission", "K1", {"tool": NAME, "input": {"command": "whoami"}, "tool_id": "e1"})])
check("…і позначили, щоб Codex спитав і сам", json.loads(out[0])["hookSpecificOutput"] == {"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": {"command": CX.MARK + "whoami"}})
PLAN = ["--role", "maker", "--plan", "--ask", ASK]; asked.clear(); check("«план»: правка — відмова, команда — питання", guard("maker", "apply_patch", PATCH, args=PLAN)[0] == 2 and guard("maker", "Bash", {"command": "whoami"}, args=PLAN)[0] == 0 and len(asked) == 1)
if os.name == "nt":
    asked.clear(); first = ["param($Dry=$true)\nif($Dry){1}", "  # x\n<# y\n #> Param ($a)", "[CmdletBinding()]\nparam()", "using namespace System", "begin {1}", "`\n param($a)", "#requires -Version 5\r\nparam($a)",
                              "# dry run\rparam($Dry=$true)", "`\rparam($a)", "` param($a)", "#requires -Version 5\rparam($a)", ";end{1}", ";dynamicparam{1}", "[A()]# ]\rparam($a)", "<# a # b #>param($a)", "[A()]`\rparam($a)", "[A()] # x\r\n` param($a)", "param#x\r($a)", "end`\n{1}"]
    t0 = time.monotonic(); long = [CX.unmarkable("<##>" * n + "ls") for n in (40, 5000)] + [CX.unmarkable("[A()]" * 3000 + "ls")]; check("рядок із самих коментарів хука не завісить", long == [False] * 3 and CX.unmarkable("<##>" * 5000 + "param($a)") and time.monotonic() - t0 < 2)
    check("скрипт, зміст якого позначка змінила б, — відмова без питання", all(guard("maker", "Bash", {"command": c})[0] == 2 for c in first) and not asked and not any(CX.unmarkable(c) for c in ("& { param($a) $a }", "python x.py --param 1", "$param = 1", "[int]$x = 1", "Get-Process", "# param\nls", "process.exe a", "clean.bat", "end-thing", "Param-Foo", "# x\rls")))
reply = {"allow": False, "message": "краще не треба"}; code, text = guard("maker", "Bash", {"command": "whoami"}); check("«ні» — відмова зі словами людини", code == 2 and "краще не треба" in text)
reply = {"allow": True}; asked.clear()
check("закрите запобіжником не питають, а відмовляють", guard("maker", "Bash", {"command": f"type {S / 'api_token'}"})[0] == 2 and not asked)
check("латка командою — відмова: змін було б не видно", guard("maker", "Bash", {"command": "apply_patch <<'EOF'\n" + PATCH["command"] + "\nEOF"})[0] == 2 and not asked)
check("не вдалося спитати — відмова", guard("maker", "Bash", {"command": "whoami"}, ask=DEAD)[0] == 2 and guard("maker", "Bash", {"command": "whoami"}, ask="%%%")[0] == 2 and guard("maker", "Bash", {"command": "whoami"}, args=["--role", "maker"])[0] == 2 and guard("maker", "Bash", {"command": "whoami"}, tid="")[0] == 2)
check("невідома чи порожня роль — заборонено все, навіть Mozok", all(guard("", t, args=a)[0] == 2 for a in (["--role", "boss"], ["--role"], ["--role", ""]) for t in ("mcp__mozok__mozok_state", "update_plan", "Bash")))
check("без ролі хук нікого не питає", guard("", "Bash", {"command": "whoami"}, args=[])[0] == 0 and not asked)

for c in list(reg.chats): reg.close(c)
web.shutdown(); print(f"{ok} ok, {fail} fail"); sys.exit(1 if fail else 0)

"""Власні ролі в розмовах із Codex (AH-302): чого роль не має, того немає на кожному рубежі; команди й правки — завжди за згодою."""
import base64, json, logging, pathlib, subprocess, sys, tempfile, threading, time, tomllib, types
import _env  # noqa: F401 — ізольована тека даних
from _codex_server import Server
from aihome_cc import agent_roles as ro, chats as ch, codex_cli as C, codex_guard as CG, codex_roles as CX, own_roles as own, paths, role_store as rs

ok = fail = 0
def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond: print("FAIL", name)
def settle(cond, t=4.0):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.01)
    return bool(cond())

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
tmp = pathlib.Path(tempfile.mkdtemp()); work = tmp / "work"; work.mkdir(); servers, ways = [], {}
def spawn(argv, cwd): servers.append(Server(argv, cwd, **ways)); return servers[-1]
reg = ch.ChatRegistry(log, state=paths.STATE, exe=lambda: None, spawn=spawn, ask_wait=3, reaper=False, codex=C.CodexCli(log, exe=lambda: "codex.exe", spawn=lambda argv: Server(argv), background=False))
f = types.SimpleNamespace(journal=types.SimpleNamespace(add=lambda *a, **k: None), chats=reg, errands=None); S = rs.RoleStore(f, log, path=tmp / "r.json")
def role(title, *cli, **k): return S.save({"title": title, "note": "", "text": f"Слова «{title}»\nдругий рядок", "areas": {"home": "read"}, "cli": list(cli), "ask": False, **k})["id"]
NONE, FILES, SHELL, EDIT, WEB = role("Дім"), role("Файли", "files"), role("Команди", "shell"), role("Правки", "edit"), role("Пошук", "web")
def go(rid, mode="manual", **meta):
    x = reg.create("Р", str(work), "", "", mode, provider="codex", role=rid); x.meta.update(meta); x.send("раз", "ui"); settle(lambda: x._turn_id and not x.owed); return x, servers[-1]
def flags(s): return [a for k, a in enumerate(s.argv) if s.argv[k - 1] == "-c"]
def stops(rid, **it):
    x, s = go(rid); s.item("started", **it); got = settle(lambda: s.code is not None, 1.0); reg.close(x.meta["id"]); return got

# ---- запуск ----
for name, rid, shell, acts, web in (("дім", NONE, 0, 0, 0), ("файли", FILES, 0, 0, 0), ("команди", SHELL, 1, 1, 0), ("правки", EDIT, 0, 1, 0), ("пошук", WEB, 0, 0, 1)):
    x, s = go(rid); fl, st = flags(s), s.of("thread/start")[0]; words = st["developerInstructions"]
    check(f"{name}: пісочниця лише для читання, питає той, хто має що робити", (st["sandbox"], st["approvalPolicy"], st["approvalsReviewer"]) == ("read-only", "untrusted" if acts else "never", "user"))
    check(f"{name}: зайве вимкнено", ("features.shell_tool=false" in fl) == (not shell) and (f'web_search="{"live" if web else "disabled"}"' in fl) and "features.apps=false" in fl and st["config"]["mcp_servers.foreign.enabled"] is False)
    check(f"{name}: слова людини й межі", "другий рядок" in words and "only for reading: home" in words and ("apply_patch" in words) == (rid == EDIT) and ("shell command in its own call" in words) == bool(shell))
    check(f"{name}: хук отримує визначення, а не id", f"--role {ro.wire(rid)} --ask " in tomllib.loads(fl[0])["hooks"]["PreToolUse"][0]["hooks"][0]["command"]); reg.close(x.meta["id"])
x, s = go(EDIT, "plan"); check("«план»: правок немає і для власної ролі", "plan mode" in s.of("thread/start")[0]["developerInstructions"] and CX.refusal(EDIT, CX.PATCH, True) and not CX.refusal(EDIT, CX.PATCH)); reg.close(x.meta["id"])
ASKW = role("Питає й шукає", "files", "web", ask=True); x, s = go(ASKW); words = s.of("thread/start")[0]["developerInstructions"]
check("про пошук Codex не питає, тож роль, яка питає про все, його не має", 'web_search="disabled"' in flags(s) and not CX.item_ok(ASKW, {"type": "webSearch"}) and CX.item_ok(WEB, {"type": "webSearch"})); reg.close(x.meta["id"])
check("…і слова агентові не обіцяють того, чого в Codex немає", "nothing else" in words and "другий рядок" in words and "read files, search the web" in ro.get(ASKW)["prompt"] and [x["ask"] for x in ro.describe() if x["id"] in (ASKW, WEB)] == [False, True] and CX.role_words("maker", "як є") == "як є")
def starts(rid, value):
    ways["cfg"] = {"web_search": value}; n = len(servers)
    try: go(rid)
    except ch.ChatError: pass
    finally: ways.clear(); [reg.close(k) for k in list(reg.chats)]
    return any(s.of("thread/start") for s in servers[n:])
check("пошук увімкнено всупереч ролі — розмови немає", not starts(NONE, "live") and not starts(NONE, "cached") and starts(NONE, "disabled") and starts(WEB, "live"))

# ---- події ----
CMD = {"type": "commandExecution", "id": "e1", "command": "whoami", "cwd": str(work), "status": "inProgress"}
PATCH, LOOK = {"type": "fileChange", "id": "f1", "changes": []}, {"type": "webSearch", "id": "w1", "query": "погода"}
check("дія, якої роль не має, — стоп", all(stops(r, **it) for r, it in ((NONE, CMD), (NONE, PATCH), (NONE, LOOK), (FILES, CMD), (SHELL, PATCH), (SHELL, LOOK), (EDIT, CMD), (WEB, CMD), (WEB, PATCH))))
check("команда без згоди — стоп, хоч роль її має й «питати» вимкнено", stops(SHELL, **CMD))
x, s = go(WEB); s.item("started", **LOOK); s.item("completed", **LOOK); time.sleep(0.2); check("пошук у ролі, що його має", s.code is None and any(e["kind"] == "tool" for e in x.events))
s.done(); settle(lambda: not x.busy); S.save({**own.find(WEB), "cli": ["files"]}); check("роль змінено: вільна розмова починає з новою", s.code is not None and (x.send("два", "ui") or settle(lambda: x._turn_id and not x.owed)) and 'web_search="disabled"' in flags(servers[-1])); reg.close(x.meta["id"])

# ---- сталі дозволи ----
def ask(rid, **meta):
    x, s = go(rid, **meta); out = {}; n = x.seq; t = threading.Thread(target=lambda: out.update(x.ask_from_cli("Bash", {"command": "whoami"}, "e1"))); t.start()
    card = lambda: next((e for e in x.events if e["kind"] == "ask" and e["seq"] > n), None); settle(lambda: card() or out, 2); c = card()
    if c: x.answer(c["req"], False, "", "ui")
    t.join(5); reg.close(x.meta["id"]); return c
check("сталий дозвіл діє лише там, де роль дозволяє не питати", ask(role("Питає", "shell", ask=True), allow=["Bash: whoami"]) is not None and ask(SHELL) is not None and ask(SHELL, allow=["Bash: whoami"]) is None)
check("«план»: сталі й тимчасові дозволи не діють", ask(SHELL, allow=["Bash: whoami"], mode="plan") is not None)
def verdict(rid, kind, **more):
    """Чи дійшов запит Codex до людини: роль, що цього не має, відмовляє сама."""
    x, s = go(rid); n = x.seq; out = []
    if kind == "net": req = ("item/commandExecution/requestApproval", {"itemId": "n1", "command": "whoami", "cwd": str(work), "networkApprovalContext": {"host": "example.com", "protocol": "https"}})
    else: s.item("started", type="fileChange", id="n1", changes=[{"path": str(work / "a.txt"), "kind": {"type": "delete"}, "diff": "a"}]); settle(lambda: (x._items.get("n1") or {}).get("edits")); req = ("item/fileChange/requestApproval", {"itemId": "n1"})
    t = threading.Thread(target=lambda: out.append(x._decision(*req)[0])); t.start()
    card = lambda: next((e for e in x.events if e["kind"] == "ask" and e["seq"] > n), None); settle(lambda: card() or out, 2); c = card()
    if c: x.answer(c["req"], True, "", "ui")
    t.join(5); reg.close(x.meta["id"]); return c["name"] if c else None, (out or [{}])[0].get("decision")
check("вилучити файл може роль, що править; мережа для команди — роль, що має команди", verdict(EDIT, "remove") == ("CodexRemove", "accept") and verdict(SHELL, "net") == ("CodexNetwork", "accept"))
check("…а решта — ні, і ширших прав не отримує жодна", ro.cli_refusal(SHELL, "CodexRemove") and ro.cli_refusal(EDIT, "CodexNetwork") and ro.cli_refusal("watcher", "CodexRemove") and all(ro.cli_refusal(r, t) for r in (SHELL, EDIT) for t in ("CodexPermissions", "CodexFolderWrite", "CodexInput")))
check("…і в переліку інструментів Claude Code цих назв немає", not any("Codex" in a for r in (SHELL, EDIT) for a in ro.tools_arg(r)))

# ---- хук окремим процесом ----
state = tmp / "state"; state.mkdir(); conf = tmp / "ask.json"; conf.write_text("{}", encoding="utf-8")
def hook(rid, tool, data, *more):
    p = subprocess.run([sys.executable, CG.__file__, str(state), "--role", rid, *more, "--ask", base64.urlsafe_b64encode(str(conf).encode()).decode()], input=json.dumps({"tool_name": tool, "tool_input": data, "cwd": str(work), "tool_use_id": "t"}).encode(), capture_output=True)
    return p.returncode
LS, ADD = {"command": "ls"}, {"command": "*** Begin Patch\n*** Add File: a.txt\n+a\n*** End Patch"}
check("хук: команда й правка — лише в ролі, що їх має", hook(ro.wire(NONE), "Bash", LS) == 2 and hook(ro.wire(SHELL), "apply_patch", ADD) == 2 and hook(ro.wire(EDIT), "Bash", LS) == 2 and hook(ro.wire(EDIT), "apply_patch", ADD) == 0)
check("хук: ядро не відповіло — команди немає", hook(ro.wire(SHELL), "Bash", LS) == 2)
check("хук: своє — так; голий id, обрізана назва, невідомий інструмент — ні", hook(ro.wire(NONE), "mcp__mozok__mozok_ha_states", {}) == 0 and hook(NONE, "mcp__mozok__mozok_ha_states", {}) == 2 and hook(ro.wire(NONE)[:-3], "update_plan", {}) == 2 and hook(ro.wire(SHELL), "spawn_agent", {}) == 2)
out = {"command": f"*** Begin Patch\n*** Add File: {tmp / 'чуже.txt'}\n+a\n*** End Patch"}; where = ("--errand", base64.urlsafe_b64encode(str(work).encode()).decode())
check("доручення з роллю: діють обидва обмеження", hook(ro.wire(EDIT), "apply_patch", out, *where) == 2 and hook(ro.wire(EDIT), "apply_patch", ADD, *where) == 0 and hook(ro.wire(NONE), "apply_patch", ADD, *where) == 2)
x = reg.create("Д", str(work), provider="codex", role=SHELL); x.meta["errand"] = "e"; check("…і запуск називає обидва", ro.wire(SHELL) in x._role_hook() and "--errand" in x._role_hook() and x._role() == SHELL)
check("ролі більше немає — розмови немає", (own.publish([]), CX.known(SHELL))[1] is False and CX.refusal(SHELL, "update_plan"))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

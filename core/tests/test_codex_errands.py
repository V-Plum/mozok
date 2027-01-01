"""AH-345: усе, що робить агент, працює і тоді, коли на комп'ютері лише Codex, — і нічого не міняється, коли лише Claude Code."""
import base64, json, logging, os, pathlib, subprocess, sys, tempfile, threading, time, tomllib, types
import _env  # noqa: F401 — ізольована тека даних
from _codex_server import Server
from aihome_cc import agent_choice as AC, chats as ch, codex_cli as C, codex_guard as CG, codex_roles as CX, chat_rules as RU, errand_agent as EA, errands as er, errand_form as ef, errand_run as ern, paths, voice_ask as VA

ok = fail = 0
def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond: print("FAIL", name)
def settle(cond, t=5.0):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.01)
    return bool(cond())
def raises(fn, part=""):
    try: fn()
    except ch.AgentError as e: return part in str(e)
    return False

log = logging.getLogger("t"); log.setLevel(logging.CRITICAL)
tmp = pathlib.Path(tempfile.mkdtemp()); work = tmp / "work"; work.mkdir()
servers, ways, have = [], {}, {"claude": None, "codex": "codex.exe"}
def spawn(argv, cwd): servers.append(Server(argv, cwd, **ways)); return servers[-1]
account = {}
cli = C.CodexCli(log, exe=lambda: have["codex"], spawn=lambda argv: Server(argv, **account), background=False)
reg = ch.ChatRegistry(log, state=paths.STATE, exe=lambda: have["claude"], spawn=spawn, ask_wait=3, reaper=False, codex=cli)
class Conf(dict):
    def set(self, k, v): self[k] = v
conf, login, asked = Conf(), {"signed_in": True}, []
def claude_login(): asked.append(1); return login
reg.choice = choice = AC.Choice(conf, reg, claude_login)
def on(claude, codex): have.update(claude="claude.exe" if claude else None, codex="codex.exe" if codex else None); cli.forget(); choice._at = -1e9

# ---- хто відповідає ----
Y, N, OUT = {"installed": True, "signed_in": True}, {"installed": False, "signed_in": False}, {"installed": True, "signed_in": False}
check("вибір: бажаний, далі той, хто ввійшов, далі встановлений", [AC.pick(*a) for a in (("codex", Y, Y), ("codex", Y, OUT), ("codex", Y, N), ("claude", N, Y), ("", Y, Y), ("", OUT, Y), ("", OUT, OUT), ("", N, OUT), ("", N, N), ("", {**OUT, "silent": True}, Y), ("дивне", N, Y))]
      == ["codex", "codex", "claude", "codex", "claude", "codex", "claude", "codex", "claude", "claude", "codex"])
on(False, True); check("лише Codex: він і відповідає, про вхід не питаємо", choice.now() == "codex" and choice.describe() == {"wanted": "", "now": "codex", "installed": ["codex"]} and not asked)
on(True, False); check("лише Claude Code: нічого не змінилось", choice.now() == "claude" and not asked and raises(lambda: choice.set("codex"), "Codex не знайдено"))
on(True, True); check("обидва, вхід є в обох — Claude Code", choice.now() == "claude" and asked)
login = {"signed_in": False}; check("з Claude Code вийшли — Codex", choice.now() == "codex"); login = {"signed_in": False, "silent": True}; check("Claude Code змовчав — це не «вийшли»", choice.now() == "claude"); login = {"signed_in": True}
check("вибір людини діє, доки той агент стоїть", choice.set("codex") == "codex" and choice.now() == "codex" and choice.describe()["wanted"] == "codex"); on(True, False); check("…прибрали — відповідає інший", choice.now() == "claude"); on(True, True)
check("модель каже, чия вона", choice.now("opus") == "claude" and raises(lambda: choice.set("gemini")) and raises(lambda: choice.set(None))); choice.set("")
check("сторінка не чекає на CLI", choice._last == "" or choice.shown() in AC.PROVIDERS)
on(False, True); x = reg.create("Без назви агента", str(work)); check("розмова без названого агента", x.PROVIDER == "codex" and reg.describe()["choice"]["now"] == "codex"); reg.close(x.meta["id"])

# ---- доручення ----
class Hold:
    def held(self): return False
f = types.SimpleNamespace(journal=types.SimpleNamespace(add=lambda *a, **k: None), lifecycle=Hold(), chats=reg, config=conf)
def book(): e = er.Errands(f, log, path=tmp / "errands.json"); e._born -= ern.START_GRACE; return e
e = book(); reg.on_rule = e.rule_changed
base = {"title": "Огляд", "prompt": "Що за ніч?", "daily": "07:00", "cwd": str(work)}
r = e.save(base, "ui"); eid = r["id"]
d = e.describe()
check("нове доручення дістає того, хто є", r["provider"] == "codex" and d["items"][0]["provider"] == "codex" and d["agent"] == "codex" and [a["id"] for a in d["agents"]] == ["codex"] and [m["id"] for m in d["agents"][0]["models"]] == ["m-big", "m-small"])
check("моделі — свого агента", e.save({**base, "id": eid, "model": "m-big", "effort": "ultra"}, "ui")["model"] == "m-big" and raises(lambda: e.save({**base, "id": eid, "model": "opus"}, "ui")) and raises(lambda: e.save({**base, "provider": "claude", "model": "m-big"}, "ui")) and raises(lambda: e.save({**base, "provider": "gemini"}, "ui")))
check("старе вікно агента не міняє", e.save({**base, "id": eid}, "ui")["provider"] == "codex"); e.save({**base, "id": eid, "model": "m-big"}, "ui")
check("запис переживає перезапуск, коли Codex мовчить", (on(False, False) or book().describe()["items"][0]["model"]) == "m-big"); on(False, True)
def go(eid=eid):
    cid = e.run_now(eid, "ui")["chat"]; x = reg.chats[cid]; settle(lambda: x._turn_id and not x.owed); return x, servers[-1]
x, s = go(); st = s.of("thread/start")[0]; argv = " ".join(s.argv)
check("запуск: розмова з Codex, питає про все, із бюджетом", x.PROVIDER == "codex" and x.is_errand() and x.meta["budget"] == ef.DEFAULT_BUDGET and (st["sandbox"], st["approvalPolicy"], st["approvalsReviewer"], st["model"]) == ("read-only", "untrusted", "user", "m-big"))
check("чужих серверів немає, Mozok знає розмову", st["config"]["mcp_servers.foreign.enabled"] is False and st["config"]["mcp_servers.mozok.env.MOZOK_CHAT_KEY"] == x.key and x.key not in argv and reg.by_key(x.meta["id"], x.key) is x)
b64 = lambda p: base64.urlsafe_b64encode(str(p).encode()).decode()      # noqa: E731
hook = tomllib.loads(s.argv[s.argv.index("-c") + 1])["hooks"]["PreToolUse"][0]["hooks"][0]
check("хук знає теку доручення", f"--role errand --errand {b64(work)} --ask " in hook["command"] and hook["timeout"] > 3600)

NAME = "PowerShell" if os.name == "nt" else "Bash"
def via_hook(tid, yes=True, always=False, command="whoami"):
    out, n = {}, x.seq; t = threading.Thread(target=lambda: out.update(x.ask_from_cli(NAME, {"command": command}, tid))); t.start()
    settle(lambda: out or any(a["kind"] == "ask" and a["seq"] > n for a in x.events)); card = next((a for a in x.events if a["kind"] == "ask" and a["seq"] > n), None)
    if card: x.answer(card["req"], yes, "", "ui", always)
    t.join(5); return card, out
card, got = via_hook("e1", always=True)
rule = e.describe()["items"][0]["allow"]
check("команда питає; «завжди» запам'ятовує саме її", card and got["allow"] and len(rule) == 1 and "whoami" in rule[0])
check("та сама вдруге — без запиту, інша — із запитом", via_hook("e2")[0] is None and via_hook("e3", False, command="hostname")[0] is not None)
FC = "item/fileChange/requestApproval"; rid = [50]
def patch(*paths, kind="add", yes=True, **p):
    """Правка кількох файлів: (чи питали, що відповіли Codex)."""
    rid[0] += 1; n, tid = x.seq, f"f{rid[0]}"
    s.item("started", type="fileChange", id=tid, status="inProgress", changes=[{"path": str(q), "kind": {"type": kind}, "diff": "a\n"} for q in paths]); s.ask(rid[0], FC, itemId=tid, **p)
    settle(lambda: s.reply(rid[0]) or any(a["kind"] == "ask" and a["seq"] > n for a in x.events)); card = next((a for a in x.events if a["kind"] == "ask" and a["seq"] > n), None)
    if card: x.answer(card["req"], yes, "", "ui")
    settle(lambda: s.reply(rid[0])); return card is not None, s.reply(rid[0])["result"]["decision"]
check("правка у своїй теці — запит, і кількох файлів теж", patch(work / "a.txt") == (True, "accept") and patch(work / "a.txt", work / "b.txt") == (True, "accept"))
check("поза текою — відмова без запиту, хоч один файл чужий", patch(tmp / "c.txt") == (False, "decline") and patch(work / "a.txt", tmp / "c.txt") == (False, "decline"))
check("вилучення чужого файла й налаштування у своїй теці — теж", patch(tmp / "c.txt", kind="delete") == (False, "decline") and patch(work / ".git" / "config") == (False, "decline") and patch(work / ".vscode" / "tasks.json") == (False, "decline"))
check("права писати в усю теку доручення не дістає", patch(work / "a.txt", grantRoot=str(work)) == (False, "decline"))
s.ask(90, "item/permissions/requestApproval", itemId="p", permissions={"network": {"enabled": True}}); settle(lambda: s.reply(90)); check("ширших прав — теж", s.reply(90)["result"]["permissions"] == {} and not x.public()["waiting"])
s.done(); settle(lambda: not x.busy); x.stop()
e.save({**base, "id": eid, "prompt": "Що за ніч?", "model": "m-big"}, "ui"); check("дозволи лишаються, коли завдання те саме", e.describe()["items"][0]["allow"] == rule)
x, s = go(); check("наступний запуск їх має", x.meta["allow"] == rule and via_hook("z1")[0] is None); s.done(); settle(lambda: not x.busy); x.stop()
x.meta.pop("errand"); x.send("далі сам", "ui"); settle(lambda: servers[-1] is not s and x._turn_id); check("власник узяв розмову собі — далі вона звичайна", "--errand" not in " ".join(servers[-1].argv) and servers[-1].of("thread/resume")[0]["approvalPolicy"] == "on-request"); x.stop()
on(True, True); check("інший агент — інша робота: дозволи починаються заново", e.save({**base, "id": eid, "provider": "claude"}, "ui").get("allow_reset") and not e.describe()["items"][0]["allow"])
check("запис Claude Code — без нового поля, як і був", "provider" not in json.loads((tmp / "errands.json").read_text(encoding="utf-8"))[0] and EA.mark({}) == EA.mark({"provider": "claude"}) == "" and EA.mark({"provider": "codex"}))
e.save({**base, "id": eid, "provider": "codex", "model": "m-big"}, "ui"); e._get(eid)["model"] = "m-gone"; check("модель зникла — доручення йде з типовою", EA.still(e._get(eid), reg) == ("", ""))
e.save({**base, "id": eid, "provider": "codex", "role": "watcher"}, "ui"); x, s = go(); check("доручення з роллю: діють обидві межі", "--role watcher --errand" in " ".join(s.argv) and "features.shell_tool=false" in s.argv); s.item("started", type="commandExecution", id="q", command="whoami", cwd=str(work), status="inProgress"); check("…і команда його зупиняє", settle(lambda: s.code is not None)); reg.close(x.meta["id"])
rows = json.loads((tmp / "errands.json").read_text(encoding="utf-8")); rows[0]["provider"] = "майбутній"; (tmp / "errands.json").write_text(json.dumps(rows), encoding="utf-8"); e2 = book()
check("агент, якого ця версія не знає: запис лишається, запуску немає", e2.describe()["items"][0]["provider"] == "майбутній" and raises(lambda: e2.run_now(eid, "ui"), "провайдер"))

# ---- голос чужого пристрою ----
on(False, True); ways.clear(); servers.clear()
q = VA.conversation(f, "s1", "HA", tmp / "voice"); q.send("Скільки градусів $skill і 5$ ?", "voice:HA"); settle(lambda: q._turn_id and not q.owed); s = servers[-1]; args = [a for k, a in enumerate(s.argv) if s.argv[k - 1] == "-c"]
check("голос у Codex: ні команд, ні AGENTS.md, ні вмінь", q.PROVIDER == "codex" and {"features.shell_tool=false", "project_doc_max_bytes=0", "skills.include_instructions=false", 'web_search="disabled"'} <= set(args) and s.of("thread/start")[0]["sandbox"] == "read-only")
check("«$назва» вміння не вмикає", s.of("turn/start")[0]["input"][0]["text"].endswith("$ skill і 5$ ?"))
check("той самий пристрій — та сама розмова", VA.conversation(f, "s1", "HA", tmp / "voice") is q and VA.conversation(f, "s2", "HA", tmp / "voice") is not q)
s.item("started", type="commandExecution", id="q", command="whoami", cwd=str(tmp), status="inProgress"); check("команда зупиняє розмову", settle(lambda: s.code is not None))
for src in (["C:/Users/x/.codex/AGENTS.md"], None):
    ways["sources"] = src; check(f"файл інструкцій користувача ({'є' if src else 'невідомо'}) — розмови немає", raises(lambda: q.send("ще", "voice:HA"), "AGENTS.md") and not q.alive())
ways.clear(); on(True, False); check("Codex прибрали — відповідає інший", VA.conversation(f, "s1", "HA", tmp / "voice").PROVIDER == "claude")
check("роль голосу: лише Mozok", CX.refusal("voice", "mcp__mozok__mozok_ha_states") is None and all(CX.refusal("voice", t) for t in ("Bash", "apply_patch", "request_user_input", "mcp__x__y")))

def net(host, answer=None, rid=[200]):
    """Codex просить мережу до host: (чи питали людину, що він почув). answer — (дозволити, завжди)."""
    rid[0] += 1; n = x.seq
    s.ask(rid[0], "item/commandExecution/requestApproval", itemId=f"n{rid[0]}", command="curl", cwd=str(work), networkApprovalContext={"host": host, "protocol": "https"})
    settle(lambda: s.reply(rid[0]) or any(a["kind"] == "ask" and a["seq"] > n for a in x.events)); card = next((a for a in x.events if a["kind"] == "ask" and a["seq"] > n), None)
    if card: x.answer(card["req"], *((False, "", "ui") if answer is None else (answer[0], "", "ui", answer[1])), **({"minutes": 60} if answer and answer[1] is False else {}))
    settle(lambda: s.reply(rid[0])); return card is not None, s.reply(rid[0])["result"]["decision"]
on(False, True); ways.clear(); e = book(); reg.on_rule = e.rule_changed; r = e.save({**base, "title": "Мережа", "model": "m-big"}, "ui"); nid = r["id"]
x, s = go(nid); check("«завжди» на мережу — лише до цієї адреси", net("a.example", (True, True)) == (True, "accept") and net("a.example") == (False, "accept") and net("evil.example") == (True, "decline"))
check("…і в дорученні записано саме її", next(i for i in e.describe()["items"] if i["id"] == nid)["allow"] == ["CodexNetwork: https://a.example"])
check("«на годину» — теж лише до цієї адреси", net("b.example", (True, False)) == (True, "accept") and net("b.example") == (False, "accept") and net("evil.example") == (True, "decline") and list(x._temp()) == ["CodexNetwork: https://b.example"])
n = x.seq; s.ask(300, "item/commandExecution/requestApproval", itemId="r", command="", cwd=str(work)); settle(lambda: s.reply(300)); check("ширші права без команди — відмова без картки", s.reply(300)["result"]["decision"] == "decline" and not any(a["kind"] == "ask" and a["seq"] > n for a in x.events))
check("загальні дозволи, дані раніше, більше не діють", RU.narrow(["CodexNetwork", "CodexPermissions", "CodexFolderWrite", "CodexInput", "Edit", "CodexNetwork: https://a.example"]) == ["Edit", "CodexNetwork: https://a.example"]
      and RU.rule_of("CodexPermissions", {"kind": "x"}) is None and RU.rule_of("CodexFolderWrite", {"folder": "x"}) is None and RU.rule_of("CodexNetwork", {"host": "a b", "protocol": ""}) is None)
s.done(); settle(lambda: not x.busy); x.stop()

# ---- з Codex вийшли ----
account["account"] = None; out = C.CodexCli(log, exe=lambda: "codex.exe", spawn=lambda argv: Server(argv, **account), background=False); reg.codex, kept = out, cli
check("змінити назву доручення можна й без входу", e.save({**base, "id": nid, "title": "Інша назва", "provider": "codex", "model": "m-big"}, "ui")["title"] == "Інша назва")
check("нова розмова з моделлю каже, що робити", raises(lambda: reg.create("x", str(work), "m-big", provider="codex"), out.describe()["problem"]) and out.describe()["problem"])
reg.codex = cli; account.clear()
check("зусилля — тієї самої моделі", raises(lambda: e.save({**base, "id": nid, "provider": "codex", "model": "m-small", "effort": "ultra"}, "ui")) and e.save({**base, "id": nid, "provider": "codex", "model": "m-small", "effort": "low"}, "ui")["effort"] == "low"
      and EA.still({"provider": "codex", "model": "m-small", "effort": "ultra"}, reg) == ("m-small", ""))
e._get(nid)["provider"] = "майбутній"; check("невідомий агент — у «Вхідних» одразу", any(p["id"] == "errand:" + nid and "не знає агента" in p["detail"] for p in e.problems()))

# ---- голос: чужі хуки, власні інструкції, зміна вибору ----
hk = lambda *names, **w: lambda rows: [*rows, *({**rows[0], "key": n, "currentHash": "h", "source": "user", "eventName": n, "command": "notes.cmd", **w} for n in names)]      # noqa: E731
q = VA.conversation(f, "s3", "HA", tmp / "voice"); ways["hooks"] = hk("sessionStart", "userPromptSubmit", "stop"); q.send("Привіт", "voice:HA"); settle(lambda: q._turn_id and not q.owed)
sent = json.dumps(servers[-1].sent); check("жоден хук користувача в голосі не діє", all(f'"{n}": {{"enabled": false}}' in sent for n in ("sessionStart", "userPromptSubmit", "stop"))); q.stop()
ways["hooks"] = hk("sessionStart", isManaged=True); check("хук, якого не вимкнути, — розмови немає", raises(lambda: q.send("ще", "voice:HA"), "хук організації")); ways.clear()
for k in ("model_instructions_file", "instructions"):
    ways["cfg"] = {k: "мої нотатки"}; check(f"власні інструкції Codex ({k}) — розмови немає", raises(lambda: q.send("ще", "voice:HA"), "власні інструкції"))
ways.clear(); ways["sources"] = ["AGENTS.md"]
check("порада вибрати Claude Code — лише коли він є", raises(lambda: q.send("ще", "voice:HA"), "з теки .codex.")); on(True, True)
check("…і вона помагає", raises(lambda: q.send("ще", "voice:HA"), "виберіть у налаштуваннях") and choice.set("claude") and VA.conversation(f, "s3", "HA", tmp / "voice").PROVIDER == "claude"); ways.clear(); choice.set("")
check("без вибору людини розмова лишається", AC.holder(reg, [q]) is q); on(True, False)
back = []; check("Codex зник на мить — розмова та сама", not AC.gone(reg, "codex", 5, lambda s: (back.append(s), have.update(codex="codex.exe"))) and back); on(True, False)
check("зник зовсім — відповідає інший", AC.gone(reg, "codex", 0) and AC.holder(reg, [q], 0) is None)
t0 = time.monotonic(); check("і чекати на зниклого вже не доводиться", all(VA.conversation(f, "s3", "HA", tmp / "voice").PROVIDER == "claude" for _ in range(3)) and time.monotonic() - t0 < 1)
on(True, True); check("вибирає Mozok — відповідає найновіша розмова", VA.conversation(f, "s3", "HA", tmp / "voice").PROVIDER == "claude")
# Ширші права в звичайній розмові: лише на один раз, і картка нічого іншого не обіцяє.
on(False, True); o = reg.create("Звичайна", str(work), provider="codex"); o.send("x", "ui"); settle(lambda: o._turn_id and not o.owed); s = servers[-1]
for rid_ in (401, 402):
    n = o.seq; s.ask(rid_, "item/permissions/requestApproval", itemId=f"w{rid_}", permissions={"network": {"enabled": True}}); settle(lambda: any(a["kind"] == "ask" and a["seq"] > n for a in o.events))
    card = next((a for a in o.events if a["kind"] == "ask" and a["seq"] > n), {}); card and o.answer(card["req"], True, "", "ui", rid_ == 401, minutes=60); settle(lambda: s.reply(rid_))
    check(f"ширші права — щоразу запит ({rid_})", card.get("once") is True and not o.meta.get("allow") and not o._temp())
s.done(); settle(lambda: not o.busy); o.stop()
# ---- перелік моделей зник на мить ----
e._get(nid).update(provider="codex", model="m-small", effort="low"); reg.codex = C.CodexCli(log, exe=lambda: "codex.exe", spawn=lambda argv: (_ for _ in ()).throw(OSError("зайнято")), background=False)
check("Codex змовчав — модель не підміняємо", EA.still(e._get(nid), reg) == ("m-small", "low")); reg.codex = kept
e._get(nid)["model"] = "m-gone"; x, s = go(nid); check("моделі вже немає — про це сказано в розмові", any(a["kind"] == "note" and "m-gone" in a["text"] for a in x.events)); s.done(); settle(lambda: not x.busy); x.stop()

# ---- хук окремим процесом ----
def guard(tool, data, root=work, role="errand", cwd=work):
    return subprocess.run([sys.executable, CG.__file__, str(tmp), "--role", role, "--errand", b64(root), "--ask", "bm8="], input=json.dumps({"tool_name": tool, "tool_input": data, "cwd": str(cwd), "tool_use_id": "t"}).encode(), capture_output=True, timeout=60)
P = lambda *names: {"command": "*** Begin Patch\n" + "".join(f"*** Add File: {n}\n+x\n" for n in names) + "*** End Patch"}      # noqa: E731
res = {}
def one(k, *a, **w): res[k] = guard(*a, **w)
jobs = [threading.Thread(target=one, args=(k, *a)) for k, a in {"своє": ("apply_patch", P("a.txt", work / "b.txt")), "чуже": ("apply_patch", P("a.txt", tmp / "c.txt")), "угору": ("apply_patch", P("../c.txt")), "git": ("apply_patch", P(".git/hooks/pre-commit")), "ядро": ("Bash", {"command": "curl http://127.0.0.1:8787/api/v1/jobs"})}.items()]
[t.start() for t in jobs]; [t.join() for t in jobs]
check("хук: правка лише у своїй теці, не налаштувань", res["своє"].returncode == 0 and all(res[k].returncode == 2 for k in ("чуже", "угору", "git")))
check("хук: ядро — лише інструментами mozok_*", res["ядро"].returncode == 2 and "mozok_" in res["ядро"].stderr.decode("utf-8"))

print(f"{ok} ok, {fail} fail")
sys.stdout.flush(); os._exit(1 if fail else 0)

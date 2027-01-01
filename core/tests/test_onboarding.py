"""Майстер першого запуску (AH-183): кроки, VMware, серцебиття, Telegram, помічник. Усе зовнішнє — заступники."""
import hashlib, io, json, logging, pathlib, subprocess, time, types, zipfile
import _env
from aihome_cc import onboarding as o, setup_mcp as sm, setup_preflight as prf, vmware as v, beat as b, tg_pair, assistant as asst, agent_gateway as g, home, i18n, paths, skills
from aihome_cc.telegram import TelegramError

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refused(fn, *a, part="", **k):
    try: fn(*a, **k)
    except (*o.ERRORS, g.GatewayError) as e: return part.lower() in str(e).lower() or print("  текст:", e) or False
    return False
log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
T = _env.DATA

# ---- VMware ----
vm_dir = T / "vmw"; vm_dir.mkdir(); (vm_dir / "vmrun.exe").write_text(""); (vm_dir / "vmware.exe").write_text("")
machines = T / "vms"; machines.mkdir()
def vmx(name, title):
    d = machines / name; d.mkdir(); p = d / f"{name}.vmx"
    p.write_text(f'displayName = "{title}"\nmemsize = "4096"\nfirmware = "efi"\nethernet0.connectionType = "bridged"\n', encoding="utf-8")
    (d / "vmware.log").write_text("\n".join(f"line {i}" for i in range(300)), encoding="utf-8"); return str(p)
ha_vm, other = vmx("ha", "Home Assistant"), vmx("win", "Windows test")
(T / "ad" / "VMware").mkdir(parents=True)
(T / "ad" / "VMware" / "inventory.vmls").write_text(f'vmlist1.config = "{ha_vm}"\nvmlist2.config = "{other}"\nvmlist3.config = "{machines}\\gone\\gone.vmx"\n', encoding="utf-8")
live, calls = {other}, []
def vmrun(argv, **k):
    calls.append(argv[3:]); cmd = argv[3]
    if cmd == "list": return types.SimpleNamespace(returncode=0, stdout=f"Total running VMs: {len(live)}\n" + "\n".join(live), stderr="")
    if cmd == "start": live.add(argv[4])
    return types.SimpleNamespace(returncode=0, stdout="", stderr="")
opened = []
vm = v.Vmware(vm_dir, vmrun, str(T / "ad"), popen=lambda a, **k: opened.append(a))
rows = vm.list()
check("перелік: дві наявні, з HA перша", [r["name"] for r in rows] == ["Home Assistant", "Windows test"] and rows[0]["ha"] and not rows[0]["running"] and rows[1]["running"])
check("налаштування машини", rows[0]["firmware"] == "efi" and rows[0]["memory_mb"] == "4096" and rows[0]["network"] == "bridged")
check("чужий шлях не приймається", refused(vm.start, r"C:\Windows\x.vmx", part="немає"))
check("запуск", "запущено" in vm.start("home assistant") and ["start", ha_vm, "nogui"] in calls)
check("уже працює", "уже працює" in vm.start("Home Assistant"))
check("перезапуск м'який", "перезапущено" in vm.restart(ha_vm) and ["reset", ha_vm, "soft"] in calls)
check("журнал", vm.log("Home Assistant", 5)["log"] == [f"line {i}" for i in range(295, 300)])
vm.console("Home Assistant"); check("консоль — вікно VMware", opened == [[str(vm_dir / "vmware.exe"), ha_vm]])
check("без VMware", v.Vmware(None, vmrun, "").folder is not None or v.Vmware(None, vmrun, "").list() == [])
check("vmrun відмовив", refused(v.Vmware(vm_dir, lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="Error: boom", stderr=""), "").running, part="boom"))
check("тека не порожня", refused(vm.plan_create, str(machines), part="порожня"))
check("відносний шлях", refused(vm.plan_create, "vms", part="теку на диску"))
check("мережева тека", refused(vm.plan_create, r"\\nas\vm", part="теку на диску"))
usage = v.shutil.disk_usage
v.shutil.disk_usage = lambda p: types.SimpleNamespace(free=10 * 2**30); check("мало місця", refused(vm.plan_create, str(T / "new"), part="вільно 10"))
v.shutil.disk_usage = lambda p: types.SimpleNamespace(free=100 * 2**30); plan = vm.plan_create(str(T / "new"))
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z: z.writestr("haos_ova-18.4.vmdk", b"DISK" * 1000)
blob = buf.getvalue(); digest = hashlib.sha256(blob).hexdigest()
def meta(url, dg=digest):
    if url == v.STABLE: return {"hassos": {"ova": "18.4", "rpi5-64": "18.5"}}
    return {"assets": [{"name": "haos_ova-18.4.vmdk.zip", "size": len(blob), "digest": "sha256:" + dg, "browser_download_url": "https://github.com/home-assistant/x.zip"}]} if url.endswith("/18.4") else {}
check("образ: версія для ВМ, а не останній випуск", v.image(meta)[0] == "18.4")
check("образ не з того місця", refused(v.image, lambda u: meta(u) if u == v.STABLE else {"assets": [{**meta(u)["assets"][0], "browser_download_url": "https://evil/x.zip"}]}))
real_image, real_open = v.image, v.urllib.request.urlopen
v.urllib.request.urlopen = lambda url, timeout=0: io.BytesIO(blob)
v.image = lambda: real_image(meta)
got = []; vm.job = {"state": "running"}; vm._create(plan, lambda *a: got.append(a))
text = (T / "new" / "home-assistant.vmx").read_text(encoding="utf-8")
check("машину створено й запущено", vm.job["state"] == "done" and got[0][0] and (T / "new" / "home-assistant.vmdk").read_bytes() == b"DISK" * 1000 and str(T / "new" / "home-assistant.vmx") in live)
check("vmx: UEFI, міст, диск", all(x in text for x in ('firmware = "efi"', 'connectionType = "bridged"', 'fileName = "home-assistant.vmdk"')) and not (T / "new" / "haos.zip").exists())
v.image = lambda: real_image(lambda u: meta(u, "0" * 64)); vm.job = {"state": "running"}; vm._create({**plan, "folder": str(T / "bad")}, None)
check("хибна сума → не розпаковуємо", vm.job["state"] == "failed" and "сумою" in vm.job["text"] and not list((T / "bad").glob("*")))
v.image, v.urllib.request.urlopen, v.shutil.disk_usage = real_image, real_open, usage

# ---- серцебиття ----
class Conf(dict):
    def get(self, k, d=None): return dict.get(self, k, d)
    def set(self, k, val): self[k] = val
conf = Conf()
class HA:
    def __init__(self): self.posts, self.down, self.autos, self.conf_ = [], False, [], {}
    on = False
    def configured(self): return self.on
    def describe(self): return {"configured": self.on, "admin": self.admin, "kind_title": "Home Assistant OS", "version": "2026.12", "url": "http://ha.test:8123"}
    admin = True
    def states(self, age=20): return self.autos if age < 1 else []      # відкладений перелік щойно записаної ще не має
    def request(self, m, p, body=None, timeout=20):
        if self.down: raise OSError("down")
        self.posts.append((m, p, body))
        if p == "/api/services": return [{"domain": "notify", "services": {"mobile_app_x": {}, "send_message": {}, "persistent_notification": {}}}]
        return {}
ha = HA(); b.link = o.link = prf.link = ha
bt = b.Beat(conf, log)
check("вимкнене серцебиття мовчить", (bt.close("stopped"), ha.posts)[1] == [])
check("сигнал", bt.send("running") and bt.fresh() and ha.posts[-1][1] == "/api/states/sensor.mozok_state")
ha.down = True; check("HA лежить — не падаємо", bt.send("running") is False and bt.error); ha.down = False
a = b.automation(["notify.mobile_app_x"])
check("автоматизація: два тригери, одне сповіщення на збій", [t["id"] for t in a["triggers"]] == ["lost", "boot"] and a["mode"] == "single")
check("повернення: заперечення в дужках", a["actions"][4]["wait_template"].startswith("{{ not (states['sensor.mozok_state'] is none"))
check("обрана служба — двічі: зник і повернувся", sum(x.get("action") == "notify.mobile_app_x" for x in a["actions"]) == 2)

# ---- Telegram ----
TOK, clock = "123456789:" + "A" * 35, [1000.0]
box = []
def api(token, method, params=None, timeout=20):
    if token != TOK: raise TelegramError("Telegram не прийняв токен бота.")
    return {"result": {"username": "home_bot"}} if method == "getMe" else {"result": box}
pr = tg_pair.Pairing(api, lambda: clock[0])
check("не токен", refused(pr.begin, "abc", True, part="не схоже"))
pub = pr.begin(TOK, True)
check("назовні — код і бот, токена немає", pub["bot"] == "@home_bot" and len(pub["code"]) == 6 and TOK not in json.dumps(pub))
msg = lambda text, typ="private", cid=55555, date=1000: {"message": {"text": text, "date": date, "chat": {"id": cid, "type": typ, "first_name": "Оля", "title": "Дім" if typ != "private" else None}}}
box[:] = [msg("000"), msg(pub["code"], "group", -100), msg(pub["code"], date=100)]
check("чужий код, група й старе не підходять", pr.poll()["found"] is None and refused(pr.take, part="ще не прийшов"))
box.append(msg(pub["code"])); check("код прийнято", pr.poll()["found"] == "Оля")
c = pr.take(); check("віддається один раз", c["chat"]["id"] == "55555" and pr.public() is None)
pub = pr.begin(TOK, False); box[:] = [{"channel_post": {"text": pub["code"], "date": 1000, "chat": {"id": -1007, "type": "channel", "title": "Дім"}}}]
check("канал для сповіщень", pr.poll()["found"] == "Дім")
clock[0] += 3600; check("код згорає", refused(pr.poll, part="минув"))

# ---- майстер ----
ha_runs = {"login": {"loggedIn": False}, "task": False, "created": None}
def run(argv, **k):
    R = lambda rc, out="": types.SimpleNamespace(returncode=rc, stdout=out, stderr="")
    if "auth" in argv: return R(0, json.dumps({**ha_runs["login"], "email": "person@example.com", "subscriptionType": "max"}))
    if "/query" in argv: return R(0, "<Task><Triggers/><Command>C:\\mozok.exe</Command></Task>") if ha_runs["task"] else R(1)
    if "/create" in argv: ha_runs["created"] = pathlib.Path(argv[argv.index("/xml") + 1]).read_text(encoding="utf-16"); ha_runs["task"] = True; return R(0)
    return R(0)
journal, tele, terms, closed = [], {}, [], []
class Tg:
    source, sent = "none", []
    def describe(self): return {"configured": self.source != "none", "bot": "@home_bot"}
    def save(self, **k): self.source, self.saved = "app", k
    def send(self, t): self.sent.append(t)
class Kr:
    d = {}
    def set_password(self, s, a, p): self.d[a] = p
    def get_password(self, s, a): return self.d.get(a)
class Ag:
    alive, launched, paused = False, None, False
    def jarvis_alive(self): return self.alive
    def jarvis_paused(self): return self.paused
    def launch_jarvis(self, argv, env, cwd, title="Jarvis"): self.launched, self.alive = (argv, env, cwd, title), True
    def open(self, prov, **k): terms.append(k); return {"id": f"t{len(terms)}"}
    def close(self, tid): closed.append(tid)
class Chats:
    chats, codex = {}, None
    def create(self, title, cwd, provider="claude"): c = types.SimpleNamespace(meta={"id": "c1", "title": title, "provider": provider}); self.chats["c1"] = c; return c
f = types.SimpleNamespace(config=conf, journal=types.SimpleNamespace(add=lambda *a, **k: journal.append(a)), telemetry=lambda: tele, telegram=Tg(), agents=Ag(), chats=Chats(),
                          mqtt_connected=lambda: False, beat=bt, run_engine_now=lambda n: None)
f.kit = skills.AgentKit(types.SimpleNamespace(get=lambda k, d=None: d), log, "http://127.0.0.1:1", is_registered=lambda: False)
kr = Kr(); f.assistant = asst.Assistant(f, log, lambda: kr)
o._claude_exe = asst._claude_exe = lambda: r"C:\claude.exe"
o.codex_exe = lambda wrapper=False: None
o.WINDOWS = prf.WINDOWS = True               # заступники нижче — для Windows; на Linux ці кроки зникають (перевірка — наприкінці)
f.setup = s = o.Onboarding(f, log, v.Vmware(vm_dir, vmrun, str(T / "ad")), run, T / "state" / "setup.json"); s.pair = tg_pair.Pairing(api, lambda: clock[0])
st = lambda i: next(x for x in s.describe()["steps"] if x["id"] == i)
do = lambda a, **p: s.do(a, p, "ui")
check("новий дім — майстер є", s.active() and s.describe()["next"] == "agent" and st("agent")["detail"].endswith("увійти"))
check("пошта з auth status назовні не йде", "example.com" not in json.dumps(s.describe(), ensure_ascii=False))
check("без входу розмови немає", refused(do, "chat", part="увійдіть"))
do("terminal", what="claude_login"); check("вхід — видимий термінал з офіційною командою", terms[-1]["command"] == '"C:\\claude.exe" auth login' and terms[-1]["once"])
check("чужа команда в термінал", refused(do, "terminal", what="format c:"))
class Codex:                    # AH-190: другий можливий агент
    have, ready, asked, told, problem = False, False, [], True, ""
    def describe(self, retry=300): self.asked.append(retry); return {"available": self.have, "ready": self.ready, "asked": self.told, "problem": self.problem}
cx = f.chats.codex = Codex()
check("Codex: входу без встановлення немає", refused(do, "terminal", what="codex_login", part="встановіть Codex"))
do("terminal", what="codex_install"); check("Codex: офіційна команда у видимому терміналі", "chatgpt.com/codex/install.ps1" in terms[-1]["command"] and terms[-1]["once"])
cx.have, o.codex_exe = True, lambda wrapper=False: r"C:\codex.exe"; do("terminal", what="codex_login")
check("Codex: вхід своєю командою", terms[-1]["command"] == '"C:\\codex.exe" login' and st("agent")["codex"]["installed"] and st("agent")["state"] == "todo" and cx.asked[-1] < 60)
check("Codex: на сервері без браузера — код для сторінки", o.setup_agent.login_command("codex_login", None, "/x/codex", False) == '"/x/codex" login --device-auth')
cx.ready = True; check("досить самого Codex", st("agent")["state"] == "done" and st("agent")["detail"] == "Codex готовий" and s.describe()["next"] == "home" and s._pf_agent()["state"] == "ok")
cx.ready = False; from aihome_cc.codex_cli import NO_LOGIN
cx.told = False; check("Codex ще не відповів — «не ввійшли» не кажемо", st("agent")["detail"] == "Перевіряю…" and st("agent")["codex"]["checking"]); cx.told = True
cx.problem = NO_LOGIN; check("просто не ввійшли: кнопка каже все сама", st("agent")["codex"]["note"] == "")
cx.problem = "Codex увійшов не через ChatGPT. Mozok працює з Codex лише під підпискою, без ключів API."; note_en = i18n.localize(st("agent"), "en")["codex"]["note"]
check("інша причина — мовою людини", note_en.startswith("Codex is not signed in through ChatGPT")); cx.problem = ""; cx.ready = True
check("помічникові в Telegram досить Codex", st("assistant")["missing"] == [] and st("assistant")["via"] == "chat")
check("кого просять, той і мусить бути готовий", refused(do, "chat", provider="claude", part="увійдіть") and refused(do, "chat", provider="x"))
do("chat"); check("розмову веде Codex", f.chats.chats["c1"].meta["provider"] == "codex"); f.chats.chats.clear()
ha_runs["login"] = {"loggedIn": True}; s._memo.clear(); check("готові обидва", st("agent")["ready"] == ["claude", "codex"] and cx.asked[-1] < 60)
s._cli_at.clear(); s.describe(); check("ніхто не входить — питаємо рідко", cx.asked[-1] == 300)
do("chat", provider="codex"); check("обрали Codex", f.chats.chats["c1"].meta["provider"] == "codex")
cx.told = False; cx.ready = False; check("CLI ще мовчить — розмова на місці", s.describe()["chat"] == "c1"); cx.told = True; cx.problem = "Codex не відповів на запит про вхід і моделі."; check("…і коли він не відповів", s.describe()["chat"] == "c1"); cx.problem = ""
check("з Codex вийшли, Claude Code готовий: майстер пропонує почати знову", s.describe()["chat"] is None); do("chat"); check("…і починає", f.chats.chats["c1"].meta["provider"] == "claude"); cx.ready = True
run_ok, s._run = s._run, lambda argv, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(argv, 30)); s._memo.clear(); check("Claude Code раз не відповів — його розмова на місці", s.describe()["chat"] == "c1")
s._run, ha_runs["login"] = run_ok, {"loggedIn": False}; s._memo.clear(); check("а з облікового запису вийшли — нова", s.describe()["chat"] is None)
asked = []; s._run = lambda argv, **k: asked.append(argv) or run_ok(argv, **k); f.agents_on = False; s._memo.clear(); n_cx = len(cx.asked)
check("агентів вимкнено — жодного CLI не питаємо", s._chat() == "c1" and asked == [] and len(cx.asked) == n_cx); del f.agents_on; s._run = run_ok
none = {"installed": False, "signed_in": False}
check("перевірка перед початком теж не каже «увійдіть» завчасно", "fix" not in o.setup_agent.preflight(none, {**none, "installed": True, "checking": True}))
ha_runs["login"] = {"loggedIn": True}; s._memo.clear(); f.chats.chats.clear()
do("chat"); check("не обирали — Claude Code", f.chats.chats["c1"].meta["provider"] == "claude"); f.chats.chats.clear(); f.chats.codex = None
s._memo.clear()
check("агент готовий → далі дім", s.describe()["next"] == "home")
check("агента пропустити не можна", refused(do, "skip", step="agent", part="потрібен"))
do("chat"); do("chat"); check("розмова одна", list(f.chats.chats) == ["c1"] and s.describe()["chat"] == "c1")
check("серцебиття чекає на дім", st("heartbeat")["state"] == "wait")
ha.on = True; ha.admin = False; check("токен не адміністратора — помилка", st("home")["state"] == "error"); ha.admin = True
check("дім готовий", st("home")["state"] == "done")
check("машина: вибір із переліку", refused(do, "vm_pick", vm="nope") and bool(do("vm_pick", vm="Home Assistant")) and st("vm")["state"] == "done")
live.discard(ha_vm); s._memo.clear(); check("машина стоїть → помилка", st("vm")["state"] == "error")
saved = []
def fake_save(fac, tool, args, actor):
    saved.append(args); ha.autos = [{"entity_id": "automation.m", "state": "on", "attributes": {"id": args["id"]}}]; return "ok"
o.ha_tools._config = lambda k, c: None; real_exec = o.ha_tools.mcp_execute; o.ha_tools.mcp_execute = fake_save
check("невідома служба", refused(do, "heartbeat", notify=["notify.evil"], part="немає"))
do("heartbeat", notify=["notify.mobile_app_x"]); check("серцебиття", conf["ha.beat"] is True and saved[0]["id"] == "mozok_heartbeat" and st("heartbeat")["state"] == "done")
ha.autos[0]["state"] = "off"; s._memo.clear(); check("вимкнена автоматизація помітна", st("heartbeat")["state"] == "error"); ha.autos[0]["state"] = "on"; s._memo.clear()
def boom(*a): raise o.ha_tools.HaToolError("ні")
conf["ha.beat"] = False; ha.autos = []; o.ha_tools.mcp_execute = boom
check("не записалось — серцебиття назад вимкнено", refused(do, "heartbeat", part="ні") and conf["ha.beat"] is False)
ha.down = True; check("HA лежить — зрозуміла відмова", refused(do, "heartbeat")); ha.down = False
exe = T / "mozok.exe"; o._exe = lambda: exe
check("без встановленого Mozok задачі не буде", refused(do, "autostart", part="не знайдено")); exe.write_text("")
do("autostart"); check("задача Windows", st("autostart")["state"] == "done" and "--hidden --watchdog" in ha_runs["created"] and "LeastPrivilege" in ha_runs["created"])
do("skip", step="alerts"); check("пропуск і повернення", st("alerts")["state"] == "skipped" and bool(do("unskip", step="alerts")) and st("alerts")["state"] == "todo")
do("test"); check("проба без Telegram іде в HA", ha.posts[-1][1].endswith("persistent_notification/create"))
r = s.telegram({"token": TOK, "purpose": "alerts"}, "ui"); check("токена у відповіді немає", TOK not in json.dumps(r) and r["pair"]["code"])
box[:] = [msg(r["pair"]["code"], "group", -100, int(clock[0]))]; s.telegram({}, "ui"); s.telegram({"save": True}, "ui")
check("сповіщення збережено", f.telegram.saved == {"token": TOK, "chat_id": "-100", "route": "direct"} and st("alerts")["state"] == "done")
do("test"); check("проба в Telegram", len(f.telegram.sent) == 1)
r = s.telegram({"token": TOK, "purpose": "assistant"}, "ui"); box[:] = [msg(r["pair"]["code"], date=int(clock[0]))]; s.telegram({}, "ui")
check("хибне ім'я не з'їдає код", refused(s.telegram, {"save": True, "name": "x"}, "ui", part="ім'я") and s.pair.public()["found"])
s.telegram({"save": True, "name": "Дживс"}, "ui")
r = s.telegram({"buttons": True}, "ui"); check("кнопки в чаті — лише через новий код для того самого бота", bool(r["pair"]["code"]) and s.pair.public()["private"] and TOK not in json.dumps(r)); s.telegram({"cancel": True}, "ui")
mute, f.assistant.token = f.assistant.token, lambda: None; check("сховище мовчить — так і кажемо", refused(s.telegram, {"buttons": True}, "ui", part="Сховище")); f.assistant.token = mute
acc = json.loads((asst.CHANNEL / "access.json").read_text(encoding="utf-8"))
check("писати помічникові може лише власник", acc["dmPolicy"] == "allowlist" and acc["allowFrom"] == ["55555"])
check("токен лише в сховищі", TOK not in json.dumps(conf, ensure_ascii=False) and TOK not in "".join(p.read_text(encoding="utf-8", errors="replace") for p in paths.STATE.rglob("*") if p.is_file()))
f.assistant.missing = lambda: ["bun"]; check("бракує — кажемо чого", asst.AssistantEngine(f, log).tick()["error"].endswith("bun")); f.assistant.missing = lambda: []
tk = asst.AssistantEngine(f, log).tick(); argv, env, cwd, title = f.agents.launched
allowed = next(x for x in argv if x.startswith("--allowedTools="))
check("помічник запущений під своїм ім'ям", tk["alive"] and title == "Дживс" and "Дживс" in argv[-1])
check("без термінала й файлів", argv[argv.index("--tools") + 1] == "Skill,ToolSearch" and "Bash" not in allowed and not any("dangerously" in x for x in argv))
check("токен — у середовищі, не в командному рядку", env["TELEGRAM_BOT_TOKEN"] == TOK and TOK not in " ".join(argv))
check("жива сесія без каналу — ще не готово", st("assistant")["state"] == "todo" and "термінал" in st("assistant")["detail"])
(asst.CHANNEL / "bot.pid").write_text(str(__import__("os").getpid())); check("канал слухає → готово", st("assistant")["state"] == "done" and st("assistant")["detail"] == "Дживс працює")
(asst.CHANNEL / "bot.pid").write_text("4194300"); check("мертвий pid не рахується", st("assistant")["state"] == "todo")
do("terminal", what="bun_install"); check("попередній разовий термінал закрито", closed[-1] == f"t{len(terms) - 1}" and s.describe()["terminal"] == f"t{len(terms)}")
f.agents.alive, f.agents.paused = False, True; check("на паузі не піднімаємо", asst.AssistantEngine(f, log).tick()["alive"] is False and not f.agents.alive); f.agents.paused = False

# ---- інструменти агента ----
gw = g.AgentGateway(f, log, g.Approvals(T / "ap.json"), g.Rules(T / "ru.json"))
out = gw._read("setup_status", {}); check("стан для агента без коду бота", "pair" not in out and len(out["steps"]) == 8 and "protect" in [x["id"] for x in out["steps"]])
check("показати крок", "відкрито" in gw._read("setup_open", {"step": "home"})["result"] and s.describe()["focus"] == "home")
check("журнал машини", len(gw._read("setup_vm", {"vm": "Home Assistant"})["log"]) == 80)
P = lambda a, **p: sm.mcp_plan(f, "setup_do", {"action": a, "params": p})
check("дія — лише зі схваленням", P("vm_restart", vm="Home Assistant")[1] == "confirm" and P("vm_restart", vm="Home Assistant")[0]["params"]["vm"] == ha_vm)
check("агент не відкриває терміналів і не ховає майстра", all(refused(P, x) for x in ("terminal", "hide", "chat", "telegram")))
check("агент не вигадає службу", refused(P, "heartbeat", notify=["notify.zzz"]))
n_terms = len(terms)
do("hide"); check("сховано", not s.active() and o.Onboarding(f, log, vm, run, T / "state" / "setup.json").active() is False)

# ---- перевірка перед початком (AH-216) ----
s._bg = lambda fn: fn()                         # у тестах фонові перевірки рахуються одразу
reset = lambda: (s._memo.clear(), s._slow.clear())
f.agents_on = False; reset()
none = s.describe(); by = {x["id"]: x["state"] for x in none["steps"]}
check("агентів вимкнено: їхні кроки не заважають закінчити майстра, і Claude Code ніхто не пропонує", by["agent"] == by["assistant"] == "na" and not {"agent", "assistant"} & {none["next"]}
      and "agent" not in [x["id"] for x in none["preflight"]["items"]])
old_born, s._born = s._born, 0
check("...служби терміналів теж ніхто не вимагає, а бота помічника не під'єднати", "терміналів" not in next(x for x in s.describe()["preflight"]["items"] if x["id"] == "ports")["detail"]
      and refused(s.telegram, {"token": "1:x", "purpose": "assistant"}, "ui"))
s._born = old_born
f.agents_shown = True; reset(); check("демо з вигаданим агентом: кроки агента на місці", st("agent")["state"] != "na")
del f.agents_on, f.agents_shown; reset()
pf = lambda i=None: (lambda d: d if i is None else next(x for x in d["items"] if x["id"] == i))(s.preflight())
seen_uk = []                                    # усі тексти, які бачила людина, — для перевірки перекладу наприкінці
def note(row):
    seen_uk.extend(x for x in (row.get("title"), row.get("detail"), row.get("note"), (row.get("fix") or {}).get("label")) if x); return row
reset(); ha_runs["login"] = {"loggedIn": False}; o._claude_exe = lambda: None
a = note(pf("agent"))
check("preflight: no CLI on a new install is the first step, not a failure; the step with both agents is offered and nothing is installed by the check",
      a["state"] == "info" and "перший крок" in a["detail"] and "action" not in a["fix"] and a["fix"]["step"] == "agent" and len(terms) == n_terms)
o._claude_exe = lambda: r"C:\claude.exe"; reset(); a = note(pf("agent"))
check("preflight: CLI without sign-in — the person signs in themself", a["state"] == "info" and a["fix"]["params"] == {"what": "claude_login"} and "самі" in a["detail"])
o._claude_exe = lambda: None; f.chats.codex = cx; cx.have, cx.ready = True, False; reset(); a = note(pf("agent")); check("preflight: Codex without sign-in", a["fix"]["params"] == {"what": "codex_login"}); f.chats.codex = None; o._claude_exe = lambda: r"C:\claude.exe"
ha_runs["login"] = {"loggedIn": True}; reset()
check("preflight: signed in", note(pf("agent"))["state"] == "ok" and "fix" not in pf("agent") and "example.com" not in json.dumps(s.preflight(), ensure_ascii=False))
f.agents.port, f.agents.host_info, started = 18791, (lambda: None), []
f.agents.ensure_host = lambda: started.append(1) or {"started": 1}
s._port_open = lambda port: False; s._born = time.time(); reset(); p = note(pf("ports"))
check("preflight: right after the core started the terminal service is 'starting', not a problem", p["state"] == "info" and "fix" not in p)
s._born = time.time() - 600; reset(); p = note(pf("ports"))
check("preflight: the terminal service is down and its port is free — offered to start", p["state"] == "bad" and p["fix"]["action"] == "host_start")
s._port_open = lambda port: True; reset(); p = note(pf("ports"))
check("preflight: something holds the port but does not answer as our service — said so without blaming 'another program' alone, no useless button",
      p["state"] == "bad" and "18791" in p["detail"] and "зависла" in p["detail"] and "fix" not in p)
f.web = types.SimpleNamespace(describe=lambda: {"enabled": True, "port": 18788, "listening": False, "error": "busy", "code": {"code": "123456"}})
p = note(pf("ports"))
check("preflight: two port problems — two whole texts, each with English; the pairing code stays out", p["state"] == "bad" and "18791" in p["detail"] and "18788" in p["note"]
      and "123456" not in json.dumps(s.preflight()) and "Порт" not in i18n.tr(p["detail"], "en") + i18n.tr(p["note"], "en"))
s._port_open = lambda port: False; reset(); p = pf("ports")
check("preflight: with two problems the start button for the first one stays", p["fix"]["action"] == "host_start" and "18788" in p["note"])
f.agents.host_info = lambda: {"started": 1}; reset(); p = note(pf("ports"))
check("preflight: the network port alone", p["state"] == "bad" and "18788" in p["detail"] and "note" not in p)
f.web = types.SimpleNamespace(describe=lambda: {"enabled": True, "port": 18788, "listening": False, "error": ""})
check("preflight: network access still opening its port is not a problem", pf("ports")["state"] == "ok")
f.web = types.SimpleNamespace(describe=lambda: {"enabled": True, "port": 18788, "listening": True, "error": ""})
p = note(pf("ports")); check("preflight: both ports listed when they work", p["state"] == "ok" and "network access (18788)" in i18n.tr(p["detail"], "en") and "ядро" not in i18n.tr(p["detail"], "en"))
f.web = types.SimpleNamespace(describe=lambda: {"enabled": False, "port": 18788, "listening": False, "error": ""})
p = note(pf("ports")); check("preflight: network access turned off is not a problem", p["state"] == "ok" and "18788" not in p["detail"] and "18791" in p["detail"])
was_on, was_down = ha.on, ha.down
ha.on = False; reset(); h = note(pf("home"))
check("preflight: no Home Assistant yet is not a failure, it is the next step", h["state"] == "info" and h["fix"] == {"label": "Відкрити крок", "step": "home"})
ha.on, ha.down = True, True; reset(); h = note(pf("home"))
check("preflight: Home Assistant does not answer", h["state"] == "bad" and h["fix"]["step"] == "home")
ha.down = False; reset(); h = note(pf("home")); check("preflight: Home Assistant answers", h["state"] == "ok" and i18n.tr(h["detail"], "en") == "Answers: http://ha.test:8123")
pings = lambda: sum(1 for x in ha.posts if x[1] == "/api/")
n0 = pings(); [s.describe() for _ in range(5)]; do("skip", step="alerts"); do("unskip", step="alerts"); s.describe()
check("preflight: the wizard's polls and clicks do not ping Home Assistant again within its interval", pings() == n0 and n0 > 0)
ha.down = True; old_url = ha.describe; reset(); pf("home"); ha.down = False
ha.describe = lambda: {**old_url(), "url": "http://new.test:8123"}
check("preflight: a changed address is checked afresh, not answered from the old one", pf("home")["state"] == "ok" and "new.test" in pf("home")["detail"])
ha.describe = old_url; reset()
held = []
s._bg = held.append; reset(); h = note(pf("home")); v = note(pf("antivirus")); s.describe(); s.describe()
check("preflight: slow checks never hold the wizard — 'checking' until the answer is there, one run per check however often it is asked",
      h["state"] == "info" and "Перевіряю" in h["detail"] and v["state"] == "info" and "Перевіряю" in v["detail"] and len(held) == 2)
[fn() for fn in held]; check("preflight: the answer arrives", pf("home")["state"] == "ok")
s._bg = lambda fn: fn()
ha.on, ha.down = was_on, was_down
s._open = lambda target: None      # на Linux її немає
s._disk = lambda p: types.SimpleNamespace(free=300 << 20); d = note(pf("disk"))
check("preflight: almost no space", d["state"] == "bad" and "0,3" in d["detail"] and d["fix"]["action"] == "open_storage")
s._disk = lambda p: types.SimpleNamespace(free=3 << 30); check("preflight: little space", note(pf("disk"))["state"] == "warn")
s._disk = lambda p: types.SimpleNamespace(free=80 << 30); check("preflight: enough space", note(pf("disk"))["state"] == "ok" and "fix" not in pf("disk"))
def bad_disk(p): raise OSError("gone")
s._disk = bad_disk; check("preflight: an unreadable disk is said so, not shown as fine or failed", note(pf("disk"))["state"] == "info")
s._disk = lambda p: types.SimpleNamespace(free=80 << 30)
av_out, av_runs = {"text": ""}, []
run0 = s._run
def run_av(argv, **k):
    if argv and "powershell" in str(argv[0]).lower(): av_runs.append(argv); return types.SimpleNamespace(returncode=0, stdout=av_out["text"], stderr="")
    return run0(argv, **k)
shown = []
s._run = run_av; s._open = lambda target: shown.append(target)
def av(text): av_out["text"] = text; reset(); return note(pf("antivirus"))
v0 = av("")
check("preflight: antivirus unknown — advice only", v0["state"] == "info" and "fix" not in v0 and "самі" in v0["detail"])
v1 = av(json.dumps({"products": ["Windows Defender", "Windows Defender"], "realtime": True}))
check("preflight: Defender alone — named once, never a problem, Windows Security offered, and Mozok adds no exclusion itself",
      v1["state"] == "info" and v1["detail"].count("Windows Defender") == 1 and v1["fix"]["action"] == "open_protection" and "винятки самі" in v1["detail"] and "Працює" not in v1["detail"])
v2 = av(json.dumps({"products": ["Windows Defender", "Shield\u0007\ufffd Pro" + "x" * 90], "realtime": False}))
check("preflight: a third-party product — its name cleaned and cut, no claim that it runs, no Windows Security button (its exclusions live elsewhere)",
      "«Shield Pro" in v2["detail"] and "\\u0007" not in json.dumps(v2) and "\\ufffd" not in json.dumps(v2) and len(v2["detail"]) < 400 and "fix" not in v2 and "зареєстровано" in v2["detail"])
v7 = av(json.dumps({"products": ["Windows Defender"], "realtime": False}))
check("preflight: Defender registered but its real-time protection off is said, with the way to Windows Security", "реальному часі вимкнено" in v7["detail"] and v7["fix"]["action"] == "open_protection" and v7["state"] == "info")
v3 = av(json.dumps({"products": "Other AV", "realtime": None})); check("preflight: one product comes as a string", "«Other AV»" in v3["detail"] and "fix" not in v3)
v4 = av(json.dumps({"products": [], "realtime": True})); check("preflight: no list, protection on", "ввімкнено" in v4["detail"] and v4["fix"]["action"] == "open_protection")
v5 = av(json.dumps({"products": [], "realtime": False})); check("preflight: nothing turned on is said plainly, not 'Defender runs'", "не показує" in v5["detail"] and "fix" not in v5)
v6 = av("not json"); check("preflight: garbage from the system is 'unknown'", v6["state"] == "info" and "Не вдалося" in v6["detail"])
av(json.dumps({"products": ["Windows Defender"], "realtime": True})); n_av = len(av_runs)
[s.describe() for _ in range(4)]; do("skip", step="alerts"); do("unskip", step="alerts"); s.describe()
check("preflight: PowerShell is not started again by polls or clicks", len(av_runs) == n_av and "UTF8" in av_runs[-1][-1])
tot = s.preflight()
check("preflight: the summary counts only real problems; it is part of the wizard's state", tot["state"] == "ok" and tot["problems"] == 0 and s.describe()["preflight"]["items"][0]["id"] == "agent"
      and [x["id"] for x in tot["items"]] == [x for x in prf.PREFLIGHT if x not in ("machine", "sandbox")])      # ті два — лише там, де агенти є окремою службою
s._disk = lambda p: types.SimpleNamespace(free=3 << 30); ha.on, ha.down = True, True; reset(); tot = s.preflight()
check("preflight: the worst state wins", tot["state"] == "bad" and tot["problems"] == 2)
ha.on, ha.down = was_on, was_down; s._disk = lambda p: types.SimpleNamespace(free=80 << 30); reset()
def boom(): raise RuntimeError("x")
s._pf_disk = boom; check("preflight: one broken check does not hide the rest", note(pf("disk"))["state"] == "info" and len(s.preflight()["items"]) == 5); del s._pf_disk
nj = len(journal)
check("fix: start the terminal service", "запущено" in do("host_start") and started == [1] and journal[-1][1] == "setup.host_start" and len(journal) == nj + 1)
f.agents.ensure_host = lambda: None; check("fix: the service that will not start says why", refused(do, "host_start", part="не запустилась"))
check("fix: open Windows Storage and Windows Security; what the request carries is ignored", "Відкрито" in do("open_storage", target="C:\\x.exe") and do("open_protection", page="calc.exe") and shown == [o.STORAGE_PAGE, o.PROTECTION_PAGE])
def no_open(t): raise OSError("x")
s._open = no_open; check("fix: a window that will not open is a plain message, not a Home Assistant error", refused(do, "open_storage", part="Відкрийте його самі"))
s._open = None; s._disk = lambda p: types.SimpleNamespace(free=3 << 30)
check("not on Windows: no button that could only fail", refused(do, "open_protection", part="лише у Windows") and "fix" not in pf("disk") and "fix" not in av(json.dumps({"products": [], "realtime": True})))
s._disk = lambda p: types.SimpleNamespace(free=80 << 30)
check("an agent cannot press these buttons", all(refused(P, x) for x in ("host_start", "open_storage", "open_protection", "open_folder")))
seen_uk += list(prf.PREFLIGHT.values())
lost = sorted({x for x in seen_uk if x != "Claude Code" and i18n.tr(x, "en") == x})
check("preflight: every text shown above — titles, details, second lines, buttons — has English", len(seen_uk) > 40 and not lost or print("  ", lost))
s._run = run0
o.WINDOWS = prf.WINDOWS = False; reset()
check("on Linux: no 'start with Windows', no Windows antivirus, installers of Linux", st("autostart")["state"] == "na" and "antivirus" not in [x["id"] for x in s.preflight()["items"]] and refused(do, "autostart", part="лише у Windows")
      and bool(do("terminal", what="claude_install")) and "install.sh" in terms[-1]["command"] and "powershell" not in terms[-1]["command"] and bool(do("terminal", what="claude_login")) and terms[-1]["command"].endswith(" auth login"))
o.WINDOWS = prf.WINDOWS = True
miss = [x for t in o.STEPS.values() for x in t[:2] if i18n.tr(x, "en") == x and x not in ("Home Assistant",)] + [x for x in sm._DO.values() if i18n.tr(x, "en") == x]
check("назви й пояснення перекладено", not miss or print("  ", miss))
print(f"{ok} ok, {fail} fail"); raise SystemExit(fail > 0)

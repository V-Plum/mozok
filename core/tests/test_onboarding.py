"""Майстер першого запуску (AH-183): кроки, VMware, серцебиття, Telegram, помічник. Усе зовнішнє — заступники."""
import hashlib, io, json, logging, pathlib, subprocess, time, types, zipfile
import _env
from aihome_cc import onboarding as o, vmware as v, beat as b, tg_pair, assistant as asst, agent_gateway as g, home, i18n, paths, skills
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
    def describe(self): return {"configured": self.on, "admin": self.admin, "kind_title": "Home Assistant OS", "version": "2026.12"}
    admin = True
    def states(self, *a): return self.autos
    def request(self, m, p, body=None, timeout=20):
        if self.down: raise OSError("down")
        self.posts.append((m, p, body))
        if p == "/api/services": return [{"domain": "notify", "services": {"mobile_app_x": {}, "send_message": {}, "persistent_notification": {}}}]
        return {}
ha = HA(); b.link = o.link = ha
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
    chats = {}
    def create(self, title, cwd): c = types.SimpleNamespace(meta={"id": "c1", "title": title}); self.chats["c1"] = c; return c
f = types.SimpleNamespace(config=conf, journal=types.SimpleNamespace(add=lambda *a, **k: journal.append(a)), telemetry=lambda: tele, telegram=Tg(), agents=Ag(), chats=Chats(),
                          mqtt_connected=lambda: False, beat=bt, run_engine_now=lambda n: None)
f.kit = skills.AgentKit(types.SimpleNamespace(get=lambda k, d=None: d), log, "http://127.0.0.1:1", is_registered=lambda: False)
kr = Kr(); f.assistant = asst.Assistant(f, log, lambda: kr)
o._claude_exe = asst._claude_exe = lambda: r"C:\claude.exe"
f.setup = s = o.Onboarding(f, log, v.Vmware(vm_dir, vmrun, str(T / "ad")), run, T / "state" / "setup.json"); s.pair = tg_pair.Pairing(api, lambda: clock[0])
st = lambda i: next(x for x in s.describe()["steps"] if x["id"] == i)
do = lambda a, **p: s.do(a, p, "ui")
check("новий дім — майстер є", s.active() and s.describe()["next"] == "agent" and st("agent")["detail"].endswith("увійти"))
check("пошта з auth status назовні не йде", "example.com" not in json.dumps(s.describe(), ensure_ascii=False))
check("без входу розмови немає", refused(do, "chat", part="увійдіть"))
do("terminal", what="claude_login"); check("вхід — видимий термінал з офіційною командою", terms[-1]["command"] == '"C:\\claude.exe" auth login' and terms[-1]["once"])
check("чужа команда в термінал", refused(do, "terminal", what="format c:"))
ha_runs["login"] = {"loggedIn": True}; s._memo.clear()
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
do("terminal", what="bun_install"); check("попередній разовий термінал закрито", closed == ["t1"] and s.describe()["terminal"] == "t2")
f.agents.alive, f.agents.paused = False, True; check("на паузі не піднімаємо", asst.AssistantEngine(f, log).tick()["alive"] is False and not f.agents.alive); f.agents.paused = False

# ---- інструменти агента ----
gw = g.AgentGateway(f, log, g.Approvals(T / "ap.json"), g.Rules(T / "ru.json"))
out = gw._read("setup_status", {}); check("стан для агента без коду бота", "pair" not in out and len(out["steps"]) == 8 and "protect" in [x["id"] for x in out["steps"]])
check("показати крок", "відкрито" in gw._read("setup_open", {"step": "home"})["result"] and s.describe()["focus"] == "home")
check("журнал машини", len(gw._read("setup_vm", {"vm": "Home Assistant"})["log"]) == 80)
P = lambda a, **p: o.mcp_plan(f, "setup_do", {"action": a, "params": p})
check("дія — лише зі схваленням", P("vm_restart", vm="Home Assistant")[1] == "confirm" and P("vm_restart", vm="Home Assistant")[0]["params"]["vm"] == ha_vm)
check("агент не відкриває терміналів і не ховає майстра", all(refused(P, x) for x in ("terminal", "hide", "chat", "telegram")))
check("агент не вигадає службу", refused(P, "heartbeat", notify=["notify.zzz"]))
do("hide"); check("сховано", not s.active() and o.Onboarding(f, log, vm, run, T / "state" / "setup.json").active() is False)
miss = [x for t in o.STEPS.values() for x in t[:2] if i18n.tr(x, "en") == x and x not in ("Home Assistant",)] + [x for x in o._DO.values() if i18n.tr(x, "en") == x]
check("назви й пояснення перекладено", not miss or print("  ", miss))
print(f"{ok} ok, {fail} fail"); raise SystemExit(fail > 0)

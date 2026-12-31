"""AH-248: рання фаза плагіна, точки розширення ядра й те, що буває, коли плагін дому не завантажився."""
import json, logging, os, time, types
import _env
from aihome_cc import checks as checks_mod, extensions, generic_watch, i18n, notifier, paths, plugin_early, plugins as pl, quiet, secrets, state, telegram
from aihome_cc.config import Config
from aihome_cc.engines import watchdog_engine as we
from aihome_cc.events import NEW, RESOLVED
from aihome_cc.extensions import ext

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
logging.getLogger("aihome_cc.extensions").addHandler(logging.NullHandler()); logging.getLogger("aihome_cc.extensions").propagate = False
cfg = Config(paths.CONFIG)
class Rows(list):
    def add(self, *a): self.append(a)
def facade(journal=True):
    return types.SimpleNamespace(config=cfg, checks=checks_mod.CheckRegistry(_env.DATA / "c.json"), journal=Rows() if journal else None, _engine_objs={})
def put(pid, early=None, code=None):
    d = paths.PLUGINS / pid; d.mkdir(parents=True, exist_ok=True)
    (d / "plugin.yaml").write_text(f"name: {pid}\n", encoding="utf-8")
    for f, text in (("early.py", early), ("plugin.py", code)):
        if text is not None: (d / f).write_text(text, encoding="utf-8")
    return d

EARLY = '''
import types
from .wd import WD
def early(api):
    api.watchdog(lambda: WD)
    api.quiet(lambda which, m: WD.asked.append((which, m)), lambda which: WD.left if which == "ha" else 0)
    api.home_assistant("http://ha.test:8123", lambda: "house-token")
    api.telegram(lambda: ("1:bot", -100))
    api.secret("mqtt_house", lambda: "pw")
'''
WD = '''
import types
WD = types.SimpleNamespace(left=0, asked=[], sent=[], CFG={}, check_ha_reachable=lambda: True, in_maintenance=lambda k: False, write_heartbeat=lambda: None, HOLD_PREFIXES=("cam:",))
WD.ha_notify = lambda text, critical=False: WD.sent.append((text, critical)); WD.telegram_direct = lambda text: WD.sent.append((text, "direct"))
'''
CODE = '''
def setup(api):
    api.expected(lambda wd: api.settings.get("excuse", ""))
    api.group("cams", "Камери дому")
    api.check("cam", "Камера", "cams", ("cam:",), "добре", lambda wd, mem, auth: (mem.__setitem__("runs", mem.get("runs", 0) + 1), [(k, k) for k in api.settings.get("bad", [])])[1])
    class E(api.Engine):
        name = "own_helper"
        def tick(self): return {"alive": True}
    api.engine(E, "Мій наглядач")
    api.helper("Домовик", "own_helper", lambda: [7], api.data_dir / "pause")
'''
d = put("house", EARLY, CODE); (d / "wd.py").write_text(WD, encoding="utf-8")
pl.RETRY = (0, 0)
SF = paths.STATE / "plugins.json"
def boot(journal=True):
    f = facade(journal); p = f.plugins = pl.Plugins(f, log); p.load_early(); return f, p

# ---- чиста установка ----
f, p = boot()
check("a plugin nobody turned on does not run early either", ext.watch is None and ext.quiet is None and p.loaded == {} and ext.watchdog() is generic_watch)
check("nothing given: no fallback logins", ext.token() is None and ext.telegram_creds() == (None, None) and secrets.get("mqtt_house") is None)
check("quiet window without a house: the file in the state folder", (quiet.start("ha", 5), 290 < quiet.left("ha") <= 300, quiet.left("self") == 0, generic_watch.in_maintenance("ha_until"))[1:] == (True, True, True))
generic_watch.set_quiet("ha", 0); check("…and over", quiet.left("ha") == 0)

# ---- дім дає своє ----
p.set_enabled("house", True, "ui"); f, p = boot()
wd = ext.watchdog(); wd.left = 42
check("early phase: own watchdog, quiet window and logins, before any module", p.loaded["house"]["error"] is None and wd.CFG == {} and quiet.left("ha") == 42 and ext.token() == "house-token")
check("the chat id is text, the secret goes by its name", ext.telegram_creds() == ("1:bot", "-100") and secrets.get("mqtt_house") == "pw" and secrets.get("nope") is None)
tg = telegram.TelegramSettings(_env.DATA / "tg.json", service="t-ext-none")
check("Telegram falls back to the house, and says so", tg.creds() == ("1:bot", "-100", "legacy"))
wd.left = 0; quiet.start("self", 30); check("the quiet window is the house's own", wd.asked == [("self", 30)])
class C:
    def get(self, k, d=None): return True if k == "engines.watchdog.notify" else d
n = notifier.Notifier(log, C()); n.announce("привіт", True); check("messages go through the house's watchdog", wd.sent == [("привіт", True)]); wd.sent.clear()

cfg.set("plugins.settings.house", {"bad": ["cam:1"]}); p.load_all()
check("the main phase follows: expected failures and the supervisor", p.loaded["house"]["error"] is None and ext.helper.name == "Домовик" and ext.excuse(wd) == "")
tel = {"own_helper": {"alive": True, "heartbeat_age_min": 3}}
it = state._helper_item(tel, False); check("the overview names the helper as the house does", it["title"] == "Домовик працює" and it["detail"] == "остання дія 3 хв тому")
check("before the first pass it is not a failure", state._helper_item({}, False)["state"] == "unknown" and i18n.tr(state._helper_item({}, False)["title"], "en") == "Домовик: not checked yet")

# ---- вартовий: пам'ять перевірок, очікувані збої ----
sent = []
def engine(f, old=None):
    f.bus = types.SimpleNamespace(publish=lambda a: sent.append((a.key, a.kind, a.severity)))
    if old is not None: we._CC_STATE.write_text(json.dumps(old), encoding="utf-8")
    e = we.WatchdogEngine(f, log); return e
def tick(e): sent.clear(); e.tick(); return list(sent)
saved = lambda: json.loads(we._CC_STATE.read_text(encoding="utf-8"))
OLD = {"ha_down": False, "ha_refused": False, "problems": {"cam:1": "cam:1"}, "some_flag": True, "streak": {"a": 2}, "pending": []}
e = engine(f, OLD)
check("a problem known before the update is not told again", tick(e) == [])
check("the memory of checks keeps its old keys and place in the file, so the previous version can read it back", saved()["some_flag"] is True and saved()["streak"] == {"a": 2} and saved()["runs"] == 1)
e._mem["odd"] = object(); tick(e); check("memory that cannot be written does not lose the rest", "odd" not in saved() and saved()["runs"] == 2)
cfg.set("plugins.settings.house", {"bad": ["cam:1", "cam:2"], "excuse": "немає світла"})
check("failures the house calls expected are neither told nor remembered", tick(e) == [] and "cam:2" not in e._prev_problems)
cfg.set("plugins.settings.house", {"bad": ["cam:1", "cam:2"]}); check("…once it is over, they are", tick(e) == [("cam:2", NEW, "warning")])
ext.expected.append(lambda wd: 1 / 0); check("a failing «expected» excuses nothing and stops nothing", ext.excuse(wd) == "" and tick(e) == [])

# ---- основна фаза впала: вартовий свій, перевірок немає ----
(d / "plugin.py").write_text("def setup(api):\n    raise RuntimeError('ой')\n", encoding="utf-8"); p.set_trusted("house", True, "ui")
f, p = boot(); p.load_all(); generic_watch.register(f.checks, free=True); [f.checks.set_enabled(c.id, False) for c in f.checks.all()]
e = engine(f); got = tick(e)
check("the main phase failed: said once; a warning, for the house's own channel rules; nothing «recovered»", got == [("plugin:house", NEW, "warning")] and tick(e) == [] and {"cam:1", "cam:2"} <= set(e._prev_problems))
check("on the overview it is critical", [(r["id"], r["state"]) for r in p.problems()] == [("plugin:house", "crit")])
check("the common checks step in", {"integrations", "internet"} <= {c.id for c in f.checks.all()} and ext.watchdog().CFG == {})
e2 = engine(f); check("a restart does not repeat it", tick(e2) == [])

# ---- рання фаза впала, зависла, змінена ----
def early(text, code=CODE):
    (d / "early.py").write_text(text, encoding="utf-8"); (d / "plugin.py").write_text(code, encoding="utf-8"); return boot(journal=False)
def dead(p): return ext.watch is None and ext.ha_token is None and ext.watchdog() is generic_watch and p.loaded["house"]["error"]
f, p = early("def early(api):\n    api.home_assistant('http://x', lambda: 'half')\n    raise ValueError('зламано')\n")
check("the early phase failed: nothing half-applied, the core goes on", "зламано" in dead(p))
f.journal = Rows(); p.load_all(); check("…and the main phase does not start", not f.checks.all() and p.engines == [])
f, p = early("import sys\nsys.exit(3)\n"); check("sys.exit() in it does not stop the core", dead(p))
f, p = early("x = 1\n"); check("no early() function", "early(api)" in dead(p))
plugin_early.WAIT_SEC = 0.3; t0 = time.time()
f, p = early("import time\ndef early(api):\n    time.sleep(1.2)\n    api.home_assistant('http://x', lambda: 'late')\n")
check("a hung early phase is left behind", "вчасно" in dead(p) and time.time() - t0 < 1.1)
time.sleep(1.2); check("…and what it does later has no effect", ext.ha_token is None and ext.token() is None)
plugin_early.WAIT_SEC = 20

class L:                                   # вхід давав плагін: без нього Home Assistant «не налаштовано»
    configured = staticmethod(lambda: False); unsure = staticmethod(lambda: False)
real_link, generic_watch.link = generic_watch.link, L
gone = []; f.incidents = types.SimpleNamespace(withdraw=lambda k: gone.extend(k))
e = engine(f, {"problems": {"cam:1": "x"}, "streak": {"a": 2}}); got = tick(e)
check("no login because the plugin failed: critical, and what was known is kept", got == [("plugin:house", NEW, "critical")] and e._prev_problems == {"cam:1": "x"} and saved()["streak"] == {"a": 2} and gone == [])
check("there was nowhere to send it: not remembered as told, so a restart says it again", saved()["plugins"] == {} and tick(e) == [] and tick(engine(f)) == [("plugin:house", NEW, "critical")])
generic_watch.telegram = types.SimpleNamespace(creds=lambda: ("t", "1", "app")); check("a channel appears: said again, once, and remembered", tick(e) == [("plugin:house", NEW, "critical")] and tick(e) == [] and "plugin:house" in saved()["plugins"])

L.configured = staticmethod(lambda: True); L.request = staticmethod(lambda *a, **k: 1 / 0); generic_watch.telegram = None
check("Home Assistant is set up but silent: not a channel", not generic_watch.has_channel()); L.request = staticmethod(lambda *a, **k: {"message": "ok"}); check("…answers: a channel", generic_watch.has_channel())
L.configured = staticmethod(lambda: False); generic_watch.telegram = types.SimpleNamespace(creds=lambda: ("t", "1", "app"))

# ---- рання фаза знову вдається: ядро перезапускається саме ----
calls, busy = [], [1]
f.lifecycle = types.SimpleNamespace(activity=lambda: {"busy": busy}, shutdown=lambda deliberate: calls.append(deliberate))
(d / "early.py").write_text("def early(api):\n    raise OSError('зайнято')\n", encoding="utf-8"); time.sleep(1); os.environ["MOZOK_SHELL_PID"] = "1"; busy.clear(); tick(e); check("still failing: no restart", calls == [])
(d / "early.py").write_text(EARLY, encoding="utf-8"); busy.append(1); tick(e); check("works again, but somebody is working: wait", calls == [] and ext.watch is None)
busy.clear(); del os.environ["MOZOK_SHELL_PID"]; tick(e); check("nobody to start the core again: no restart", calls == []); os.environ["MOZOK_SHELL_PID"] = "1"
e._save_state, keep = lambda: False, e._save_state; tick(e); check("the mark cannot be written: no restart, or it would loop", calls == []); e._save_state = keep
tick(e); check("idle: the core restarts itself; the probe turns nothing on", calls == [False] and ext.watch is None and ext.token() is None)
tick(e); tick(engine(f)); e9 = engine(f); e9.facade = f; tick(e9); check("…not in a loop", calls == [False]); del os.environ["MOZOK_SHELL_PID"]
f, p = early(EARLY); check("fixed: the early phase runs", p.loaded["house"]["error"] is None); f.journal = Rows(); p.load_all()
cfg.set("plugins.settings.house", {"bad": ["cam:1"]}); e = engine(f); check("…and it is told", tick(e) == [("plugin:house", RESOLVED, "info")])
generic_watch.link, generic_watch.telegram = real_link, None
flaky = "import pathlib\ndef early(api):\n    m = pathlib.Path(__file__).with_name('__pycache__') / 'n'\n    m.parent.mkdir(exist_ok=True)\n    n = int(m.read_text()) if m.exists() else 0\n    m.write_text(str(n + 1))\n    if n == 0: raise OSError('зайнято')\n"
f, p = early(flaky); check("a file busy at start: the second try is enough", p.loaded["house"]["error"] is None and ext.watch is None)
f, p = early(EARLY); f.journal = Rows()

p.set_trusted("house", False, "ui"); (d / "early.py").write_text(EARLY + "\n# інше\n", encoding="utf-8"); f, p = boot()
check("changed files: the early phase waits for a person too", "змінились" in dead(p)); p.set_enabled("house", True, "ui")
two = put("second", "def early(api):\n    api.telegram(lambda: ('2:x', 1))\n"); p.set_enabled("second", True, "ui"); f, p = boot()
check("two plugins cannot give the same thing", ext.telegram_creds()[0] == "1:bot" and "інший плагін" in p.loaded["second"]["error"]); check("…and trying again would not help: no retry, no restart", p.loaded["second"]["early"] is None and not p.recovered()); p.loaded["second"]["early"] = "failed"; check("…even if asked", not p.recovered()); p.set_enabled("second", False, "ui")
real, n = pl.Plugins._admit, []
def held(self, folder):
    n.append(1)
    if len(n) < 2: raise PermissionError("зайнято")
    return real(self, folder)
pl.Plugins._admit = held; f, p = boot(); check("a plugin file busy at start is tried again", p.loaded["house"]["error"] is None and len(n) == 2)
n = []; pl.Plugins._admit = lambda self, folder: (_ for _ in ()).throw(PermissionError("зайнято")); f, p = boot(); pl.Plugins._admit = real; check("…and picked up later", p.loaded["house"]["early"] == "failed" and p.recovered())
(d / "wd.py").write_text("WD = 1 / 0\n", encoding="utf-8"); p.set_enabled("house", True, "ui"); f, p = boot(); (d / "wd.py").write_text(WD, encoding="utf-8"); p.set_enabled("house", True, "ui"); check("the probe reads the plugin's own files anew", p.loaded["house"]["error"] and p.recovered())

# ---- двигун увімкнено, а дати його нікому: плагін застарів ----
cfg.set("engines.own_helper", {"enabled": True}); f, p = boot(); p.load_all()
f._engine_objs = {x.name: x for x in p.engines}; check("every engine of config.yaml has an owner", p.broken() == {} and p.problems() == [])
f._engine_objs = {}; e = engine(f, {"plugins": {}, "problems": {}}); check("told by the watchdog, for a house channel as a warning", tick(e) == [("plugin:engine:own_helper", NEW, "warning"), ("cam:1", NEW, "warning")])
p.loaded["house"]["error"] = "x"; check("another reason for the same trouble is not «recovered»", tick(e) == [("plugin:house", NEW, "warning")]); p.loaded["house"]["error"] = None
check("back to the first one: only what is really over is told", tick(e) == [("plugin:engine:own_helper", NEW, "warning"), ("plugin:house", RESOLVED, "info")]); check("an engine nobody provides is a problem, not silence", list(p.broken()) == ["plugin:engine:own_helper"] and p.problems()[0]["state"] == "crit")
check("it is in English too", all("а" > ch or ch > "я" for ch in i18n.tr(p.problems()[0]["title"], "en")))
SF.write_text("{", encoding="utf-8"); f, p = boot(journal=False); check("the list of plugins cannot be read: critical, ahead of the rest", list(p.broken()) == ["plugin:unsigned"] and p._notes)
p.unsigned = False; check("…until the restart, though a person has already confirmed the list", list(p.broken()) == ["plugin:unsigned"] and not p.healed("plugin:unsigned") and [r["state"] for r in p.problems()] == ["crit"])
f.journal = Rows(); p.load_all(); check("journal rows of the early phase are not lost", any(r[1] == "plugin.unsigned" for r in f.journal) and not p._notes)

# ---- вікно тиші й вартовий — незалежні ----
ext.clear(); own = types.SimpleNamespace(in_maintenance=lambda k: False); ext.quiet = extensions.Quiet(lambda w, m: None, lambda w: 300)
check("only the quiet window is the house's own: the engine respects it", we.WatchdogEngine._hushed(own)); ext.clear()
check("only the watchdog is: its window counts too", we.WatchdogEngine._hushed(types.SimpleNamespace(in_maintenance=lambda k: True)) and not we.WatchdogEngine._hushed(own))

# ---- MQTT: помічник є, зламаний, його немає ----
from aihome_cc.adapters.mqtt_adapter import MqttAdapter
def discovery(helper, broken):
    out = []; ext.helper = helper; ad = MqttAdapter(types.SimpleNamespace(plugins=types.SimpleNamespace(broken=lambda: broken)), log, {}); ad.disc = "ha"
    ad.client = types.SimpleNamespace(publish=lambda t, v, retain=False: out.append((t, v))); ad._publish_discovery(); return {t: v for t, v in out if "jarvis" in t}
a, b, c = discovery(extensions.Helper("Домовик", "own_helper", list, d), {}), discovery(None, {"x": "y"}), discovery(None, {})
check("the helper's entity carries the house's name", len(a) == 2 and any("Домовик Alive" in v for v in a.values()))
check("the plugin failed: the entity stays and says offline", list(b.values()) == ["offline"]); check("no helper: what older versions announced is removed", len(c) == 2 and set(c.values()) == {""}); ext.clear()

# ---- у робочому коді немає чужого дому ----
import ast, re
bad, words = [], re.compile(r"solarman|jarvis|\\AIHome|plum_house|off-grid", re.I)
STABLE = {"jarvis", "agent_jarvis.json", "agents:jarvis", "agents.jarvis", "jarvis_alive", "jarvis_heartbeat_age", "jarvis/alive", "jarvis/heartbeat_age", "agents.jarvis_in_host"}     # сталі ідентифікатори: людина їх не бачить
for p_ in [*sorted((_env.CORE / "aihome_cc").rglob("*.py")), _env.CORE / "mcp_server.py"]:
    tree = ast.parse(p_.read_text(encoding="utf-8")); docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    bad += [f"{p_.name}:{n.lineno}: {n.value[:60]}" for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs and words.search(n.value) and n.value not in STABLE]
check("no text or path of one particular house in the core", not bad or print(bad))
ext.clear()
print(f"{ok} ok, {fail} fail"); raise SystemExit(1 if fail else 0)

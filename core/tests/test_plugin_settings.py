"""Форми налаштувань плагінів і каталог (AH-189)."""
import json, logging, re, shutil, types
import _env
import yaml
from aihome_cc import i18n, paths, plugin_settings as ps, plugin_shelf as shelf, plugin_yaml as py, plugins as pl
from aihome_cc.actions import ActionRegistry, Journal
from aihome_cc.checks import CheckRegistry
from aihome_cc.config import Config
from aihome_cc.jobs import JobRegistry

ok = fail = 0
def check(name, cond, got=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name, got)
def refused(fn, *a, part=""):
    try: fn(*a); return False
    except (ps.SettingsError, pl.PluginError, ValueError) as e: return part in str(e)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
cfg = Config(paths.CONFIG)
def load():
    f = types.SimpleNamespace(config=cfg, checks=CheckRegistry(_env.DATA / "c.json"), journal=Journal(_env.DATA / "j.jsonl"), log=log,
                              jobs=JobRegistry(log, _env.DATA / "none.yaml", _env.DATA / "js.json", _env.DATA / "jl"))
    f.actions = ActionRegistry(f.journal, log); p = pl.Plugins(f, log); p.load_all(); return f, p
def put(pid, text, code=None):
    d = paths.PLUGINS / pid; d.mkdir(parents=True, exist_ok=True); (d / "plugin.yaml").write_text(text, encoding="utf-8")
    if code: (d / "plugin.py").write_text(code, encoding="utf-8")
row = lambda p, pid: next(r for r in p.describe()["plugins"] if r["id"] == pid)
S = lambda e, v, dc=None: {"entity_id": e, "state": v, "last_changed": "2026-01-01T00:00:00+00:00", "attributes": {"device_class": dc, "friendly_name": e}}
def states(*xs): py.link = types.SimpleNamespace(states=lambda *_: list(xs))

# ---- опис полів ----
F = lambda *fs: ps.fields({"settings": list(fs)})
num = {"key": "n", "title": "Число", "type": "number", "default": 5, "min": 1, "max": 9}
check("a plugin without settings has an empty form", ps.fields({}) == [] and refused(ps.clean, [], {"a": 1}, part="немає налаштувань"))
check("a bad description is refused, not shown as an odd form", all(refused(F, x) for x in (
    {"key": "Bad key", "title": "t"}, {"key": "a", "type": "text"}, {"key": "a", "title": "t", "type": "color"}, {"key": "a", "title": "t", "type": "choice"},
    {"key": "a", "title": "t", "type": "number"}, {**num, "default": 99}, {**num, "min": "1"}, "text", {"key": "a", "title": "t", "type": "choice", "options": [True, False]})))
check("two fields with one key", refused(F, num, num) and refused(ps.fields, {"settings": {"a": 1}}))
check("a password never becomes a field", all(refused(F, {"key": k, "title": "t"}, part="паролі") for k in ("password", "bot_token", "api_key", "wifi_secret")) and F({"key": "tokens_left", "title": "t"}))
fs = F(num, {"key": "who", "title": "Хто", "required": True}, {"key": "loud", "title": "Гучно", "type": "flag"},
       {"key": "kind", "title": "Вид", "type": "choice", "options": ["a", {"value": "b", "title": "Бе"}]})
check("defaults", ps.values(fs, None) == {"n": 5, "who": "", "loud": False, "kind": "a"} and ps.missing(fs, ps.values(fs, {})) == ["Хто"])
check("a stored value that no longer fits gives way to the default", ps.values(fs, {"n": 50, "who": "x", "loud": "yes", "kind": "z"}) == {"n": 5, "who": "x", "loud": False, "kind": "a"})
check("what comes from the form is checked", all(refused(ps.clean, fs, x) for x in (
    {}, {"n": "5"}, {"n": True}, {"n": None}, {"n": 10}, {"n": float("nan")}, {"who": " "}, {"who": "a\nb"}, {"who": "x" * 501}, {"loud": 1}, {"kind": "c"}, {"else": 1})))
check("and good values pass", ps.clean(fs, {"n": 1.5, "who": " я ", "loud": True, "kind": "b"}) == {"n": 1.5, "who": "я", "loud": True, "kind": "b"})
check("substitution keeps the type; inside a line it is text", ps.fill({"below": "{settings.n}", "t": ["{name} < {settings.n}", 3]}, {"n": 5}) == {"below": 5, "t": ["{name} < 5", 3]})
check("an unknown substitution is an error", refused(ps.fill, "{settings.zzz}", {"n": 1}, part="zzz"))

# ---- форма плагіна дому ----
put("warm", '''
name: Тепло
settings:
  - {key: entity, title: Датчик, required: true}
  - {key: limit, title: Поріг, type: number, default: 20}
checks: [{id: t, title: Тепло, entity: "{settings.entity}", above: "{settings.limit}"}]
''')
f, p = load()
check("a plugin that needs an answer cannot be switched on before it is given", refused(p.set_enabled, "warm", True, "ui", part="Датчик") and row(p, "warm")["missing"] == ["Датчик"] and not row(p, "warm")["enabled"])
p.set_settings("warm", {"entity": "sensor.a", "limit": 25}, "ui")
check("the form is saved to config.yaml and journaled without the values", cfg.get("plugins.settings.warm") == {"entity": "sensor.a", "limit": 25}
      and any(e["action"] == "plugin.settings" and "Датчик, Поріг" in json.dumps(e, ensure_ascii=False) and "sensor.a" not in json.dumps(e) for e in f.journal.tail(5)))
p.set_enabled("warm", True, "ui"); f, p = load(); states(S("sensor.a", "24"), S("sensor.b", "99"))
c = f.checks.get("warm.t")
check("the check uses the settings", p.loaded["warm"]["error"] is None and c.run(None, {}, True) == [] and not row(p, "warm")["restart"])
n = len(f.journal.tail(50)); p.set_settings("warm", {"limit": 25}, "ui")
check("nothing changed: no journal row, no restart", len(f.journal.tail(50)) == n and not row(p, "warm")["restart"])
p.set_settings("warm", {"limit": 23}, "ui")
check("a change asks for a restart", row(p, "warm")["restart"] and cfg.get("plugins.settings.warm") == {"entity": "sensor.a", "limit": 23})
p.set_settings("warm", {"limit": 25}, "ui"); check("put back: no restart needed", not row(p, "warm")["restart"]); p.set_settings("warm", {"limit": 23}, "ui")
f, p = load(); check("and works after it", len(f.checks.get("warm.t").run(None, {}, True)) == 1)
cfg.set("plugins.settings.warm", {}); f, p = load()
check("the answer is gone from config.yaml: the plugin says what is missing", "Датчик" in p.loaded["warm"]["error"] and "SettingsError" not in p.loaded["warm"]["error"] and not row(p, "warm")["restart"])
p.set_settings("warm", {"entity": "sensor.a"}, "ui"); check("filled in again: a restart is offered", row(p, "warm")["restart"])
put("nosuch", 'name: N\nchecks: [{id: a, title: A, entity: "{settings.x}", state: "on"}]'); p.set_enabled("nosuch", True, "ui"); f, p = load()
check("a check that refers to a missing setting stops only its plugin", "settings.x" in p.loaded["nosuch"]["error"] and p.loaded["warm"]["error"] is None)
put("odd", "name: O\nsettings: [{key: password, title: P}]")
check("a wrong description is an error on the list, and nothing switches on", "паролі" in row(p, "odd")["error"] and refused(p.set_enabled, "odd", True, "ui") and refused(p.set_settings, "odd", {"password": "x"}, "ui"))
check("unknown plugins", refused(p.set_settings, "../warm", {"limit": 1}, "ui") and refused(p.set_settings, "nope", {"limit": 1}, "ui"))

# ---- те, що люди вписали в config.yaml руками ----
hand = F({"key": "n", "title": "Число", "type": "number", "default": 5, "max": 90, "whole": True}, {"key": "t", "title": "Текст"})
check("a quoted number is a number, a bare one in a text field is text", ps.values(hand, {"n": "20", "t": 7}) == {"n": 20, "t": "7"} and ps.unfit(hand, {"n": "20", "t": 7}) == [])
check("what does not fit is named", ps.unfit(hand, {"n": "many", "t": None}) == ["n"] and refused(ps.clean, hand, {"n": 1.5}, part="ціле") and ps.clean(hand, {"n": 3.0}) == {"n": 3} and refused(ps.clean, hand, {"n": 10**400}))
cfg.set("plugins.settings.hand", {"n": "many", "other": 1}); ps.save(cfg, "hand", hand, {"t": "x"})
check("saving one field leaves the rest of the lines alone and writes no defaults", cfg.get("plugins.settings.hand") == {"n": "many", "other": 1, "t": "x"})
ps.save(cfg, "hand", hand, {"n": 5}); check("agreeing to the default replaces the odd value", cfg.get("plugins.settings.hand.n") == 5 and ps.unfit(hand, cfg.get("plugins.settings.hand")) == [])
was = cfg.get("plugins"); cfg.set("plugins", {"settings": None}); ps.save(cfg, "hand", hand, {"t": "y"})
check("an empty «settings:» line does not get in the way", cfg.get("plugins.settings.hand") == {"t": "y"}); cfg.set("plugins", was)
put("mess", "name: M\nsettings: [{key: a, title: A, type: choice, options: 5}]\nen: [1]"); put("mess2", "name: M\nsettings: {a: 1}\nchecks: 7")
check("a broken description spoils only its own row", row(p, "mess")["error"] and row(p, "mess2")["error"] and row(p, "warm")["name"] == "Тепло")
put("dawn", "name: D\nsettings: [{key: host, title: H, default: bad}]"); (paths.PLUGINS / "dawn" / "early.py").write_text("def early(api):\n    assert api.settings['host'] == 'good'\n", encoding="utf-8")
p.set_enabled("dawn", True, "ui"); pl.RETRY = (0,); f, p = load(); p.load_early()
check("the early phase failed because of a setting", p.loaded["dawn"]["error"] and not row(p, "dawn")["restart"])
p.set_settings("dawn", {"host": "good"}, "ui"); check("the setting is fixed: a restart is offered", row(p, "dawn")["restart"]); p.set_enabled("dawn", False, "ui")

# ---- код ----
put("coded", "name: К\nsettings: [{key: a, title: A, default: x}]", "def setup(api):\n    api.log.seen = dict(api.settings)\n")
cfg.set("plugins.settings.coded", {"own": 1}); p.set_enabled("coded", True, "ui"); f, p = load()
check("code sees the defaults and its own extra lines", log.seen == {"own": 1, "a": "x"})
p.set_settings("coded", {"a": "y"}, "ui")
check("the form does not wipe the extra lines", cfg.get("plugins.settings.coded") == {"own": 1, "a": "y"})
from aihome_cc.plugin_early import EarlyApi
check("the early phase sees the same", EarlyApi("coded", paths.PLUGINS / "coded", cfg, log).settings == {"own": 1, "a": "y"})

# ---- каталог ----
offers = {o["id"]: o for o in p.describe()["offers"]}
check("the catalog is offered", len(offers) >= 5 and "low_batteries" in offers)
CYR = re.compile(r"[а-яіїєґ]", re.I)
for pid in offers:
    d = shelf.HERE / pid; m = yaml.safe_load((d / "plugin.yaml").read_text(encoding="utf-8")); en = m["en"]
    check(f"{pid}: only a description — no code, actions or jobs", [x.name for x in d.iterdir()] == ["plugin.yaml"] and not {"actions", "jobs", "groups"} & set(m) and m["id"] == pid)
    words = [m["name"], m["summary"]] + [x for c in m["checks"] for x in (c["title"], c["ok"], c["message"])] + [x for s in ps.fields(m) for x in (s["title"], s["hint"], s["unit"], *(o["title"] for o in s["options"]))]
    check(f"{pid}: every word has English", all(not CYR.search(w) or (w in en and not CYR.search(en[w])) for w in words), [w for w in words if CYR.search(w) and w not in en])
    p.add(pid, "ui")
    check(f"{pid}: added switched off", not row(p, pid)["enabled"] and (paths.PLUGINS / pid / "plugin.yaml").is_file())
    need = {s["key"]: "sensor.x" for s in ps.fields(m) if s["required"] and not s["default"]}
    if need: p.set_settings(pid, need, "ui")
    p.set_enabled(pid, True, "ui")
f, p = load()
check("every plugin of the catalog loads", all(p.loaded[x]["error"] is None and p.loaded[x]["checks"] >= 1 for x in offers), {x: p.loaded[x]["error"] for x in offers})
check("what is added is no longer offered; twice is refused", p.describe()["offers"] == [] and refused(p.add, "low_batteries", "ui", part="вже є") and refused(p.add, "../x", "ui") and refused(p.add, "nope", "ui"))
states(S("sensor.b1", "10", "battery"), S("sensor.b2", "20", "battery"), S("binary_sensor.w", "on", "window"), S("binary_sensor.d", "on", "door"), S("sensor.x", "unavailable"))
def run(i, mem=None):
    mem = {} if mem is None else mem; f.checks.get(i).run(None, mem, True); return [k for k, _ in f.checks.get(i).run(None, mem, True)]
check("batteries, windows, silence", run("low_batteries.low") == ["low_batteries.low:sensor.b1"] and run("open_too_long.open") == ["open_too_long.open:binary_sensor.w", "open_too_long.open:binary_sensor.d"] and run("silent_sensors.gone") == ["silent_sensors.gone:sensor.x"])
check("the message carries the setting", f.checks.get("open_too_long.open").run(None, {}, True)[0][1] == "binary_sensor.w: відчинено довше, ніж 30 хв")
states(S("binary_sensor.bat", "on", "battery")); check("a battery that only says low", run("low_batteries.flag") == ["low_batteries.flag:binary_sensor.bat"] and run("open_too_long.open") == ["open_too_long.open:missing"])
seen = lambda pid, *xs: (states(*xs), f.checks.get(pid).run(None, {}, True))
N = lambda e, v, name, dc=None: {**S(e, v, dc), "attributes": {"friendly_name": name, "device_class": dc, "unit_of_measurement": "%"}}
seen("low_batteries.low", N("sensor.k", "9", "Кухня", "battery")); seen("open_too_long.open", N("binary_sensor.w", "on", "Вікно", "window")); seen("silent_sensors.gone", N("sensor.x", "unavailable", "Плита"))
from aihome_cc import plugin_checks as pc
real, pc.time = pc.time, types.SimpleNamespace(sleep=lambda s: None); seen("site_or_device.up"); pc.time = real
for body in ("notify.mobile\n\nmessage: немає зв'язку", "alias: x\nmessage: заряд 5, вимкни все", "alias: A · увімкнено · Б\nactions: []", "light.turn_on\n\nbrightness: 5"):
    check("what the owner approves is never rewritten by a plugin's words", i18n.localize({"summary": body}, "en")["summary"] == body)
i18n.SAID["F"] = "Check F"
check("nor is the name of what it acts on", i18n.localize({"tool": "t", "risk": "low", "target": "F"}, "en")["target"] == "F" and i18n.localize({"detail": "F"}, "en")["detail"] == "Check F"); del i18n.SAID["F"]
for text, eng in (("Кухня: заряд 9 %", "Кухня: charge 9 %"), ("Вікно: відчинено довше, ніж 30 хв", "Вікно: open for more than 30 min"), ("Плита: немає зв'язку", "Плита: no connection"),
                  ("sensor.x: не відповідає", "sensor.x: does not answer"), ("Сутностей для перевірки «Важливі датчики на зв'язку» немає в Home Assistant", "Home Assistant has no entities for the check “Important sensors are connected”")):
    check(f"a warning in English: {eng}", i18n.tr(text, "en") == eng, i18n.tr(text, "en"))
# число за межею: показ міняється щохвилини, датчик замовкає
import datetime
from aihome_cc.plugin_checks import entity_problems
def at(v, ago): return {**S("sensor.f", v), "last_changed": datetime.datetime.fromtimestamp(T - ago, datetime.timezone.utc).isoformat()}
T, mem, rule = 1_800_000_000, {}, {"title": "t", "entity": "sensor.f", "above": -12, "minutes": 30}
def step(v, after, ago=5): return [x for _, x in entity_problems("f", rule, [at(v, ago - after)], T + after, mem)]
check("a changing reading does not restart the clock", step("-11", 0) == [] and step("-10.5", 900) == [] and step("-9", 1800) == ["sensor.f: -9"])
mem = json.loads(json.dumps(mem))
check("the sensor went silent: the trouble goes on", step("unavailable", 2700) == ["sensor.f: -9"] and step("unknown", 3600) == ["sensor.f: -9"])
hole = entity_problems("f", rule, [], T + 3700, json.loads(json.dumps(mem)))
check("one pass without the entity is not a recovery", [x for _, x in hole] == ["sensor.f: -9"])
check("cold again: over, and the clock starts anew", step("-18", 4500) == [] and step("-11", 5400) == [])
m2 = {}
def two(v, after, r=rule): return entity_problems("z", r, [at(v, 5 - after)] if v else [], T + after, m2)
two("-11", 0); two(None, 900); check("a missed pass does not lose the start", len(two("-11", 1800)) == 1)
m2 = {}; two("-11", 0); check("one reading and then silence is not a trouble", two("unavailable", 3000) == [])
m2 = {}; two("-11", 0); check("a long break starts the clock anew", entity_problems("z", rule, [at("-11", -864000 + 5)], T + 864000, m2) == [])
m2 = {}; two("-11", 0); check("another limit too", entity_problems("z", {**rule, "above": -13}, [at("-11", 5 - 1800)], T + 1800, m2) == [])
H = 3600
m2 = {}; hourly = [two(v, i * (H + 5)) for i, v in enumerate(("-11", "-10", "-9"))]
check("a watchdog that comes once an hour still sees it", [len(x) for x in hourly] == [0, 1, 1])
m2 = {"plugin_over.z": {"sensor.f": {"since": 1, "text": "x"}}}; check("a memory of another shape is forgotten, not a crash", two("-11", 0) == [] and len(two("-11", 1800)) == 1)
m2["known"] = {"z:sensor.f": "sensor.f: -11"}
check("dead for hours, then Home Assistant restarts: still a trouble", len(two("unavailable", 9 * H)) == 1 and len(two(None, 9 * H + 900)) == 1 and len(two("unavailable", 10 * H)) == 1)
i18n.SAID.clear(); check("removed for good: over", two(None, 11 * H) and two(None, 13 * H) and two(None, 15 * H) == [])
m2 = {}; two("-11", 0); two("-11", 1800); check("a check paused for days starts anew", two("-11", 240 * H, rule) == [])
def open_then(v, after, **bad):
    global m2
    m2 = {}; two("-11", 0); two("-11", 1800); m2["known"] = {"z:sensor.f": "sensor.f: -11"}; m2["plugin_over.z"]["over"]["sensor.f"].update(bad)
    return [x for _, x in two(v, after)]
check("the computer was off for days: an open trouble is not a recovery", open_then("-10", 240 * H) == ["sensor.f: -10"] and open_then("unavailable", 240 * H) == ["sensor.f: -11"] and open_then(None, 240 * H) == ["sensor.f: -11"] and open_then("-18", 240 * H) == [])
check("a damaged memory does not break the check", open_then("-10", 2700, since=None) == ["sensor.f: -10"] and open_then("unavailable", 2700, seen="x") == [] and open_then(None, 2700, gone="x") == [])
def shut(known):
    global m2
    m2 = {}; two("-11", 0); two("-11", 1800); m2["known"] = {"z:sensor.f": "x"}; two(None, 2 * H); m2["known"] = known
    return len(two(None, 60 * H)), len(two("-10", 60 * H + 900))
check("gone just before the computer was switched off: those hours are not an absence", shut({"z:sensor.f": "x"}) == (1, 1))
m2 = {}; two("-11", 0); two("-11", 1800); m2["known"] = {}; check("paused for an hour and resumed: the clock starts anew", two("-11.9", 5400) == [] and len(two("-11.9", 7200)) == 1)
def gone(mem, *xs): return entity_problems("e", {"title": "t", "entity": "sensor.f", "state": "on", "must_exist": True}, list(xs), T, mem)
m3 = {}; check("nothing found once: Home Assistant may still be loading", gone(m3) == [] and gone(m3, S("sensor.f", "off")) == [] and gone(m3) == [] and [k for k, _ in gone(m3)] == ["e:missing"])
check("said before a restart: goes on", [k for k, _ in gone({"known": {"e:missing": "x"}})] == ["e:missing"])
m2 = {}; two("-11", 0); two("-11", 1800); check("and does not repeat an old value", two("unavailable", 240 * H) == [])
both, m2 = {**rule, "state": "unavailable", "minutes": 0}, {}; two("-11", 0, both)
check("silence named in the same check does not drop the trouble", two("unavailable", 60, both) == [("z:sensor.f", "sensor.f: -11")] and len(two("unavailable", 120, both)) == 1)
en_rule, m2 = {**rule, "minutes": 0, "message": "{name}: тепло", "message_en": "{name}: warm"}, {}; two("-11", 0, en_rule); i18n.SAID.clear(); two("-18", 60, en_rule)
check("its English survives a restart of the core", i18n.tr("sensor.f: тепло", "en") == "sensor.f: warm")
check("silent without a trouble before is not this check's business", entity_problems("g", rule, [at("unavailable", 9999)], T, {}) == [])
check("a reading that has stood long enough counts at once", len(entity_problems("h", rule, [at("-5", 3600)], T, {})) == 1)
states(S("sensor.x", "unavailable")); check("a dead freezer sensor is told", run("freezer_warm.silent") == ["freezer_warm.silent:sensor.x"])
from aihome_cc.plugin_checks import tcp_problem
check("an impossible port is a trouble, not a crash", [k for k, _ in tcp_problem("x", {"title": "t", "tcp": "127.0.0.1:80.5"})] == ["x:tcp"])
states(S("sensor.x", "-5")); check("a warm freezer", run("freezer_warm.warm") == ["freezer_warm.warm:sensor.x"])
states(S("sensor.x", "-18")); check("a cold one", run("freezer_warm.warm") == [])
# тека зникла, дозвіл лишився: доданий заново плагін сам не вмикається
shutil.rmtree(paths.PLUGINS / "low_batteries"); f, p = load(); p.add("low_batteries", "ui"); f, p = load()
check("a plugin added again waits for the owner", not row(p, "low_batteries")["enabled"] and "low_batteries" not in p.loaded)
check("the journal is readable in English", not CYR.search(i18n.tr("Плагін «X» додано з каталогу", "en") + i18n.tr("Плагін «X»: змінено налаштування — Y", "en") + i18n.tr("Спершу заповніть налаштування: Y", "en")))
print(f"{ok} ok, {fail} fail"); raise SystemExit(bool(fail))

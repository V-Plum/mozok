"""Інструменти Home Assistant для агентів (AH-184). HA — заступник: нічого справжнього не викликається."""
import copy, io, json, types, urllib.error, urllib.parse
import _env  # noqa: F401
from aihome_cc import ha_tools as h, agent_gateway as g
import logging, pathlib, tempfile

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refused(fn, *a, part=""):
    try: fn(*a)
    except (h.HaToolError, g.GatewayError) as e: return part.lower() in str(e).lower() or print("  текст:", e) or False
    return False

def st(e, s, **a): return {"entity_id": e, "state": s, "attributes": a, "last_changed": "2026-01-01T00:00:00+00:00", "last_updated": "2026-01-01T00:00:00+00:00"}

class HA:
    """Маленький Home Assistant: стани, конфіги, виклики; broken — id, які «не завантажуються»."""
    def __init__(self):
        self.states_ = [st("light.hall", "off", friendly_name="Світло в холі"), st("light.room", "on", friendly_name="Лампа", access_token="S3CRET"),
                        st("binary_sensor.motion", "off", friendly_name="Рух"), st("lock.door", "locked", friendly_name="Замок"),
                        st("cover.gate", "closed", friendly_name="Ворота"), st("switch.boiler", "on", friendly_name="Бойлер"),
                        st("switch.lamp", "on"), st("sensor.t", "21.5", unit_of_measurement="°C", friendly_name="Температура")]
        self.conf = {("automation", "1"): {"id": "1", "alias": "Стара", "triggers": [{"trigger": "state", "entity_id": "binary_sensor.motion"}],
                                           "conditions": [], "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.hall"}}]}}
        self.off, self.broken, self.calls, self.reject, self.down = set(), set(), [], None, False
    def all(self):
        rows = list(self.states_)
        for (k, i), c in self.conf.items():
            rows.append(st(f"{k}.x{i}" if k != "script" else f"script.{i}", "unavailable" if c.get("alias") in self.broken else "off" if i in self.off else "on",
                           friendly_name=c.get("alias") or c.get("name"), **({"id": i} if k != "script" else {})))
        return rows
    def configured(self): return True
    def request(self, method, path, body=None, timeout=20):
        if self.down: raise OSError("x")
        self.calls.append((method, path, body))
        if path == "/api/states": return self.all()
        if path.startswith("/api/config/"):
            _, _, _, kind, _, cid = path.split("/"); cid = urllib.parse.unquote(cid); key = (kind, cid)
            if method == "GET" or method == "DELETE":
                if key not in self.conf: raise urllib.error.HTTPError(path, 404, "nf", {}, io.BytesIO(b'{"message":"Resource not found"}'))
                return copy.deepcopy(self.conf[key]) if method == "GET" else self.conf.pop(key)
            self.conf[key] = {"id": cid, **copy.deepcopy(body)}; return {"result": "ok"}
        if path == "/api/template": return "21.5"
        if path == "/api/services": return [{"domain": "light", "services": {"turn_on": {"description": "On", "fields": {"adv": {"fields": {"brightness_pct": {"description": "b", "required": True}}}}}}},
                                            {"domain": "lock", "services": {"unlock": {}}}]
        if path.startswith("/api/services/"): return []
        if path.startswith("/api/history/"): return [[{"last_changed": "a", "state": "1"}, {"last_changed": "b", "state": "3"}, {"last_changed": "c", "state": "unavailable"}]]
        raise AssertionError(path)
    def ws(self, *cmds):
        out = []
        for c in cmds:
            t = c["type"]
            if t == "config/area_registry/list": out.append([{"area_id": "hall", "name": "Хол"}])
            elif t == "config/device_registry/list": out.append([{"id": "d", "area_id": "hall", "name": "Lamp"}])
            elif t == "config/entity_registry/list": out.append([{"entity_id": "light.hall", "device_id": "d", "platform": "mqtt", "unique_id": "u"}, {"entity_id": "script.night", "unique_id": "night"}, {"entity_id": "switch.boiler", "unique_id": "b", "id": "regboiler"}])
            elif t == "validate_config": out.append({"actions": {"valid": self.reject is None, "error": self.reject}})
            elif t == "search/related": out.append({"automation": ["automation.x1"]})
            elif t == "system_log/list": out.append([{"name": "mqtt", "message": ["boom one"], "level": "ERROR", "timestamp": 5, "count": 2}, {"name": "zha", "message": ["other"], "level": "WARNING", "timestamp": 9}])
            elif t in ("automation/config", "script/config"):
                k, i = c["entity_id"].split("."); cfg = self.conf.get((k, i if k == "script" else i[1:])); out.append({"config": copy.deepcopy(cfg)} if cfg else None)
            elif t == "trace/list": out.append([{"run_id": "r1", "timestamp": {"start": "s"}, "last_step": "action/0", "script_execution": "finished", "trigger": "state"}])
            elif t == "trace/get": out.append({"trace": {"action/0": [{"path": "action/0", "timestamp": "1", "error": "bad"}]}, "script_execution": "error"} if c["run_id"] == "r1" else None)
            else: raise AssertionError(t)
        return out

ha = HA(); ha.conf[("script", "night")] = {"id": "night", "alias": "Ніч", "sequence": [{"action": "light.turn_off", "target": {"entity_id": "light.hall"}}]}; h.link = ha; h.time.sleep = lambda s: None
conf = {"ha.protected": ["switch.boiler*"]}
rows = []
fac = types.SimpleNamespace(config=types.SimpleNamespace(get=lambda k, d=None: conf.get(k, d)),
                            journal=types.SimpleNamespace(add=lambda *a: rows.append(a)))
R = lambda t, **a: h.mcp_read(fac, t, a)
P = lambda t, **a: h.mcp_plan(fac, t, a)
X = lambda t, clean: h.mcp_execute(fac, t, clean, "mcp:тест", wait=0)

# --- читання
r = R("ha_states"); check("без фільтрів — лічильники", r["domains"]["light"] == 2 and "entities" not in r)
r = R("ha_states", search="хол"); check("пошук за зоною й назвою", [e["id"] for e in r["entities"]] == ["light.hall"])
check("фільтр стану", R("ha_states", domain="light", state="on")["found"] == 1)
r = R("ha_entity", entity="light.room"); check("токен камери не віддається", "S3CRET" not in json.dumps(r) and r["used_in"]["automation"])
check("нема сутності", refused(h.mcp_read, fac, "ha_entity", {"entity": "light.none"}, part="немає"))
r = R("ha_history", entity="sensor.t"); check("історія чисел", (r["min"], r["max"], r["mean"]) == (1, 3, 2) and r["changes"] == 3)
check("шаблон", R("ha_template", template="{{1}}")["result"] == "21.5")
r = R("ha_services", domain="light")["services"]["light.turn_on"]; check("поля з розділів", "обов'язкове" in r["fields"]["brightness_pct"] and r["callable"])
check("замок не викликати", R("ha_services", domain="lock")["services"]["lock.unlock"]["callable"] is False)
check("перелік автоматизацій", R("ha_configs", kind="automation")["items"][0]["id"] == "1")
check("скрипт має id", R("ha_configs", kind="script")["items"][0]["id"] == "night")
check("чужий kind", refused(h.mcp_read, fac, "ha_configs", {"kind": "../x"}, part="kind"))
check("текст автоматизації", R("ha_config_get", kind="automation", id="1")["config"]["alias"] == "Стара")
check("id без шляхів", refused(h.mcp_read, fac, "ha_config_get", {"kind": "automation", "id": "../../x"}, part="id"))
check("прогони", R("ha_trace", kind="automation", id="1")["runs"][0]["run_id"] == "r1")
check("кроки прогону", R("ha_trace", kind="automation", id="1", run_id="r1")["steps"][0]["error"] == "bad")
r = R("ha_log"); check("журнал: найновіше перше", [e["source"] for e in r["entries"]] == ["zha", "mqtt"])
check("журнал: пошук", R("ha_log", search="boom")["found"] == 1)
ha.down = True; check("HA мовчить", refused(h.mcp_read, fac, "ha_states", {}, part="не відповідає")); ha.down = False

# --- межі
base = {"alias": "Нова", "triggers": [{"trigger": "state", "entity_id": "binary_sensor.motion", "to": "on"}], "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.hall"}}]}
def cfg(*actions, **kw): return {**base, "actions": list(actions), **kw}
def bad(name, part, *actions, **kw): check("відмова: " + name, refused(h.mcp_plan, fac, "ha_config_save", {"kind": "automation", "config": cfg(*actions, **kw)}, part=part))
bad("замок", "замки", {"action": "lock.unlock", "target": {"entity_id": "lock.door"}})
bad("ворота через homeassistant", "ворота", {"action": "homeassistant.turn_on", "target": {"entity_id": "cover.gate"}})
bad("ворота у списку", "ворота", {"action": "homeassistant.toggle", "target": {"entity_id": ["light.hall", "cover.gate"]}})
bad("старий синтаксис", "замки", {"service": "lock.unlock", "entity_id": "lock.door"})
bad("у choose", "замки", {"choose": [{"conditions": [], "sequence": [{"action": "lock.unlock"}]}]})
bad("у if/else", "замки", {"if": [], "then": [{"action": "light.turn_on"}], "else": [{"action": "lock.unlock"}]})
bad("у repeat", "замки", {"repeat": {"count": 1, "sequence": [{"action": "lock.unlock"}]}})
bad("у parallel", "замки", {"parallel": [{"sequence": [{"action": "lock.unlock"}]}]})
bad("служба шаблоном", "шаблоном", {"action": "{{ 'lock.unlock' }}"})
bad("ціль шаблоном", "шаблоном", {"action": "homeassistant.turn_on", "target": {"entity_id": "{{ x }}"}})
bad("замок у шаблоні цілі", "замки", {"action": "homeassistant.turn_on", "data": {"entity_id": "{{ 'lock.door' }}"}})
bad("зона через homeassistant", "зони", {"action": "homeassistant.turn_off", "target": {"area_id": "hall"}})
bad("дія пристрою", "людина", {"device_id": "d", "domain": "lock", "type": "unlock", "entity_id": "lock.door"})
bad("сирий MQTT", "недоступна", {"action": "mqtt.publish", "data": {"topic": "x"}})
bad("консоль", "недоступна", {"action": "shell_command.x"})
bad("рестарт", "недоступна", {"action": "homeassistant.restart"})
bad("захищена сутність", "захистив", {"action": "switch.turn_off", "target": {"entity_id": "switch.boiler"}})
bad("час числом", "рядком", {"action": "light.turn_on"}, conditions=[{"condition": "time", "after": 39600}])
bad("без назви", "alias", {"action": "light.turn_on"}, alias="")
bad("без дій", "дій")
bad("вигадана сутність", "light.nope", {"action": "light.turn_on", "target": {"entity_id": "light.nope"}})
check("сцена із замком", refused(h.mcp_plan, fac, "ha_config_save", {"kind": "scene", "config": {"name": "S", "entities": {"lock.door": "unlocked"}}}, part="замки"))
ha.reject = "extra keys"; bad("HA не приймає", "extra keys", {"action": "light.turn_on"}); ha.reject = None
check("читати замок в умові можна", P("ha_config_save", kind="automation", config=cfg({"condition": "state", "entity_id": "lock.door", "state": "locked"}, {"action": "light.turn_on", "target": {"entity_id": "light.hall"}}))[1] == "confirm")
p = P("ha_config_save", kind="automation", config=cfg({"action": "script.night"}, {"action": "light.turn_off", "target": {"area_id": "hall"}}))
check("власник бачить застереження", "script.night" in p[4] and "зону" in p[4] and "⚠" in p[4])
check("жодного запису під час планів", not any(m in ("POST", "DELETE") and "/config/" in u for m, u, _ in ha.calls))

# --- запис
p = P("ha_config_save", kind="automation", config=base); p2 = P("ha_config_save", kind="automation", config=base)
check("новий запис: confirm, текст видно", p[1] == "confirm" and "Створити" in p[2] and "light.hall" in p[4])
check("той самий текст — той самий id", p[0] == p2[0])
t = X("ha_config_save", p[0]); check("створено", "Збережено" in t and ha.conf[("automation", p[0]["id"])]["alias"] == "Нова")
new = {**ha.conf[("automation", "1")], "alias": "Стара 2"}
p = P("ha_config_save", kind="automation", id="1", config=new)
check("зміна: видно різницю", "-alias: Стара" in p[4] and "+alias: Стара 2" in p[4] and "Змінити" in p[2])
check("без змін — відмова", refused(h.mcp_plan, fac, "ha_config_save", {"kind": "automation", "id": "1", "config": ha.conf[("automation", "1")]}, part="Змін немає"))
ha.off.add("1"); t = X("ha_config_save", p[0]); check("вимкнена лишилась вимкненою", "вимкнена" in t); ha.off.clear()
b = R("ha_config_get", kind="automation", id="1")["backups"]; check("копія є", len(b) == 1)
check("копія читається", R("ha_config_get", kind="automation", id="1", version=b[0])["config"]["alias"] == "Стара")
check("версія без шляхів", refused(h.mcp_read, fac, "ha_config_get", {"kind": "automation", "id": "1", "version": "../x"}, part="версії"))
check("текст змінили тим часом", refused(X, "ha_config_save", p[0], part="змінили"))
p = P("ha_config_save", kind="automation", id="1", config={**new, "alias": "Зламана"}); ha.broken.add("Зламана")
check("не завантажилась — повернуто", refused(X, "ha_config_save", p[0], part="повернуто") and ha.conf[("automation", "1")]["alias"] == "Стара 2")
p = P("ha_config_save", kind="automation", config={**base, "alias": "Зламана"})
check("нова зламана — прибрано", refused(X, "ha_config_save", p[0], part="повернуто") and ("automation", p[0]["id"]) not in ha.conf)
check("чужий id", refused(h.mcp_plan, fac, "ha_config_save", {"kind": "automation", "id": "999", "config": base}, part="немає"))
p = P("ha_config_delete", kind="automation", id="1"); X("ha_config_delete", p[0]); check("видалено", ("automation", "1") not in ha.conf)
b = h._backups("automation", "1")[0]; old = R("ha_config_get", kind="automation", id="1", version=b)["config"]
p = P("ha_config_save", kind="automation", id="1", config=old); X("ha_config_save", p[0]); check("видалене повертається за тим самим id", ha.conf[("automation", "1")]["alias"] == "Стара 2")
p = P("ha_config_save", kind="script", config={"alias": "Вечір у холі", "sequence": [{"action": "light.turn_on", "target": {"entity_id": "light.hall"}}]})
check("id скрипта — латинкою", p[0]["id"] == "vechir_u_kholi" and "Збережено" in X("ha_config_save", p[0]))

# --- чуже в чинному тексті: лишити можна, додати ні, а замок — ніколи
rest = {"action": "rest_command.x"}
ha.conf[("automation", "5")] = {"id": "5", **cfg(rest, {"action": "light.turn_on", "target": {"entity_id": "light.gone"}})}
p = P("ha_config_save", kind="automation", id="5", config=cfg(rest, {"action": "light.turn_on", "target": {"entity_id": "light.gone"}}, alias="Інша"))
check("наявне лишається з застереженням", "rest_command.x" in p[4].split("\n\n")[0] and "light.gone" in p[4].split("\n\n")[0])
ha.conf[("automation", "6")] = {"id": "6", **cfg({"action": "lock.unlock"})}
check("замок із чинного тексту теж не зберегти", refused(h.mcp_plan, fac, "ha_config_save", {"kind": "automation", "id": "6", "config": cfg({"action": "lock.unlock"}, alias="Інша")}, part="замки"))

# --- обхід: небезпечне всередині скрипта, сцени, групи, іншої автоматизації
seq = lambda *a: {"alias": "С", "sequence": list(a)}
ha.conf[("script", "opens")] = {"id": "opens", **seq({"action": "lock.unlock", "target": {"entity_id": "lock.door"}})}
ha.conf[("script", "outer")] = {"id": "outer", **seq({"action": "script.opens"})}
ha.conf[("script", "fine")] = {"id": "fine", **seq({"action": "light.turn_on", "target": {"entity_id": "light.hall"}})}
ha.conf[("script", "loop")] = {"id": "loop", **seq({"action": "script.loop"})}
ha.states_ += [st("scene.away", "x", entity_id=["light.hall", "lock.door"]), st("scene.soft", "x", entity_id=["light.hall"]), st("scene.hue", "x"),
               st("group.all", "on", entity_id=["switch.boiler"]), st("script.yaml_one", "off")]
no = lambda *a, part="": refused(h.mcp_plan, fac, *a, part=part)
call = lambda s, e="", **d: ("ha_call", {"service": s, "entities": e, "data": d})
check("скрипт із замком", no(*call("script.turn_on", "script.opens"), part="усередині script.opens"))
check("скрипт як служба", no(*call("script.opens"), part="замки"))
check("скрипт у скрипті", no(*call("script.outer"), part="script.opens"))
check("безпечний скрипт", bool(P("ha_call", service="script.fine")))
check("скрипт сам у собі не зациклює", bool(P("ha_call", service="script.loop")))
check("скрипту з YAML не видно", no(*call("script.yaml_one"), part="YAML"))
check("скрипту немає", no(*call("script.nope"), part="немає"))
check("запуск автоматизації із замком", no(*call("automation.trigger", "automation.x6"), part="усередині"))
check("вимкнути таку автоматизацію можна просити", bool(P("ha_call", service="automation.turn_off", entities="automation.x6")))
check("запуск безпечної автоматизації", bool(P("ha_call", service="automation.trigger", entities="automation.x1")))
check("сцена із замком", no(*call("scene.turn_on", "scene.away"), part="усередині scene.away"))
check("сцена без складу", no(*call("scene.turn_on", "scene.hue"), part="не показує"))
check("безпечна сцена", bool(P("ha_call", service="scene.turn_on", entities="scene.soft")))
check("scene.apply із замком у data", no(*call("scene.apply", "scene.soft", entities={"lock.door": "unlocked"}), part="замки"))
check("група із захищеним", no(*call("homeassistant.turn_off", "group.all"), part="захистив"))
for name, act, part in (("скрипт", {"action": "script.opens"}, "усередині"), ("scene:", {"scene": "scene.away"}, "усередині"),
                        ("scene.apply", {"action": "scene.apply", "data": {"entities": {"lock.door": "unlocked"}}}, "замки"),
                        ("запуск іншої", {"action": "automation.trigger", "target": {"entity_id": "automation.x6"}}, "усередині"),
                        ("скрипт за шаблоном", {"action": "script.turn_on", "target": {"entity_id": "{{ x }}"}}, "поіменно"),
                        ("скрипти зони", {"action": "script.turn_on", "target": {"area_id": "hall"}}, "поіменно"),
                        ("дія пристрою за номером у реєстрі", {"device_id": "d", "domain": "switch", "type": "turn_on", "entity_id": "regboiler"}, "захистив")):
    check("у тексті автоматизації: " + name, no("ha_config_save", {"kind": "automation", "config": cfg(act)}, part=part))

p = P("ha_config_save", kind="automation", config=cfg({"action": "light.turn_on", "target": {"entity_id": "light.hall"}}, {"action": "script.turn_on", "target": {"entity_id": "script.fine"}}, alias="Чиста"))
check("названі цілі — без застережень", "⚠" not in p[4])

# --- виклик служби
p = P("ha_call", service="light.turn_on", entities="light.hall, light.room", data={"brightness_pct": 5})
check("виклик: видно цілі й поля", "Світло в холі" in p[4] and "brightness_pct" in p[4] and p[1] == "confirm")
X("ha_call", p[0]); check("виклик пішов", ("POST", "/api/services/light/turn_on", {"brightness_pct": 5, "entity_id": ["light.hall", "light.room"]}) in ha.calls)
def nocall(name, part, **a): check("виклик заборонено: " + name, refused(h.mcp_plan, fac, "ha_call", a, part=part))
nocall("замок", "замки", service="lock.unlock", entities="lock.door")
nocall("ворота", "ворота", service="homeassistant.turn_on", entities="cover.gate")
nocall("ціль у data", "entities", service="light.turn_on", entities="light.hall", data={"entity_id": "lock.door"})
nocall("зона", "поіменно", service="light.turn_off", entities="light.hall", data={"area_id": "hall"})
nocall("без цілі", "entities", service="light.turn_off")
nocall("all", "не схоже", service="light.turn_off", entities="all")
nocall("рестарт", "недоступна", service="homeassistant.restart")
nocall("mqtt", "недоступна", service="mqtt.publish", data={"topic": "x"})
nocall("захищене", "захистив", service="switch.turn_off", entities="switch.boiler")
nocall("чужий домен", "домени різні", service="light.turn_on", entities="switch.lamp")
check("правило лише для буденного", h.mcp_rule("ha_call", p[0], "", "") and h.mcp_rule("ha_call", {"service": "script.turn_on", "entities": ["script.night"]}, "", "") is None
      and h.mcp_rule("ha_config_save", {}, "", "") is None)

# --- AH-268: до закритого власником не дістатись в обхід — через «all», зону, мітку, шаблон, змінні скрипта
REGX = {"config/area_registry/list": [{"area_id": "hall", "name": "Хол", "floor_id": "f1", "labels": []}, {"area_id": "tech", "name": "Технічна", "floor_id": "f0", "labels": ["danger"]}],
        "config/device_registry/list": [{"id": "d", "area_id": "hall", "name": "Lamp"}, {"id": "dboil", "area_id": "tech", "name": "Boiler", "labels": ["heavy"]}],
        "config/entity_registry/list": [{"entity_id": "light.hall", "device_id": "d", "platform": "mqtt", "unique_id": "u"}, {"entity_id": "script.night", "unique_id": "night"},
                                        {"entity_id": "switch.boiler", "unique_id": "b", "id": "regboiler", "device_id": "dboil"}, {"entity_id": "switch.lamp", "unique_id": "l", "area_id": "hall"},
                                        {"entity_id": "switch.boiler_aux", "unique_id": "ba", "labels": ["own"]}, {"entity_id": "light.tech", "unique_id": "lt", "area_id": "tech"},
                                        {"entity_id": "lock.door", "unique_id": "ld", "id": "0123456789abcdef0123456789abcdef"}]}
ws0 = ha.ws
ha.ws = lambda *cmds: [REGX[c["type"]] if c["type"] in REGX else ws0(c)[0] for c in cmds]
h._REG = None
def fine(name, part, *actions, **kw):
    try: p = h.mcp_plan(fac, "ha_config_save", {"kind": "automation", "config": cfg(*actions, **kw)}); check("можна: " + name, part in p[4])
    except h.HaToolError as e: check("можна: %s (відмова: %s)" % (name, e), False)
SW = "switch.turn_off"
bad("усі вимикачі через all", "закрите", {"action": SW, "target": {"entity_id": "all"}})
bad("all у старому записі", "закрите", {"service": SW, "entity_id": "all"})
bad("all у data", "закрите", {"action": SW, "data": {"entity_id": ["switch.lamp", "ALL"]}})
bad("all через homeassistant", "для всіх", {"action": "homeassistant.turn_off", "target": {"entity_id": "all"}})
fine("усе світло через all", "light.turn_off", {"action": "light.turn_off", "target": {"entity_id": "all"}})
bad("зона із закритим вимикачем", "закрите", {"action": SW, "target": {"area_id": "tech"}})
bad("зона списком", "закрите", {"action": SW, "target": {"area_id": ["hall", "tech"]}})
bad("зона в data", "закрите", {"action": SW, "data": {"area_id": "tech"}})
bad("зона в data_template", "закрите", {"action": SW, "data_template": {"area_id": "tech"}})
bad("поверх", "закрите", {"action": SW, "target": {"floor_id": "f0"}})
bad("мітка зони", "закрите", {"action": SW, "target": {"label_id": "danger"}})
bad("мітка пристрою", "закрите", {"action": SW, "target": {"label_id": "heavy"}})
bad("мітка сутності", "закрите", {"action": SW, "target": {"label_id": "own"}})
bad("пристрій", "закрите", {"action": SW, "target": {"device_id": "dboil"}})
fine("зона без закритого", "зону", {"action": SW, "target": {"area_id": "hall"}})
fine("світло в зоні, де закрито лише вимикач", "зону", {"action": "light.turn_off", "target": {"area_id": "tech"}})
ha.ws = lambda *cmds: (_ for _ in ()).throw(OSError("ws down")); h._REG = None
bad("реєстр не відповідає — зона не вгадується", "не відповідає", {"action": SW, "target": {"area_id": "hall"}})
ha.ws = lambda *cmds: [REGX[c["type"]] if c["type"] in REGX else ws0(c)[0] for c in cmds]; h._REG = None
TPL = {"action": "switch.turn_on", "target": {"entity_id": "{{ states('input_text.x') }}"}}
bad("ціль-шаблон у домені, де є закрите", "шаблон", TPL)
bad("зона шаблоном", "шаблон", {"action": SW, "target": {"area_id": "{{ a }}"}})
bad("шаблон у data_template", "шаблон", {"action": "switch.turn_on", "data_template": {"entity_id": "{{ x }}"}})
bad("ціль цілком шаблоном", "шаблон", {"action": "switch.turn_on", "target": "{{ t }}"})
fine("ціль-шаблон у домені без закритого", "шаблон", {"action": "light.turn_on", "target": {"entity_id": "{{ x }}"}})
ha.conf[("automation", "7")] = {"id": "7", "alias": "Людська", "triggers": base["triggers"], "actions": [TPL]}
try: p = P("ha_config_save", kind="automation", id="7", config={"alias": "Людська 2", "triggers": base["triggers"], "actions": [TPL, base["actions"][0]]}); check("дію з шаблоном, яку написала людина, агент лишає — із застереженням", "шаблон" in p[4])
except h.HaToolError as e: check("дію з шаблоном, яку написала людина, агент лишає (%s)" % e, False)
check("але змінити в ній шаблон не може", refused(h.mcp_plan, fac, "ha_config_save", {"kind": "automation", "id": "7", "config": {"alias": "Людська", "triggers": base["triggers"],
      "actions": [{"action": "switch.turn_on", "target": {"entity_id": "{{ 'switch.' ~ 'boiler' }}"}}]}}, part="шаблон"))
bad("data_template із воротами", "ворота", {"action": "homeassistant.turn_on", "data_template": {"entity_id": "cover.gate"}})
bad("data_template із закритим", "захистив", {"action": "switch.turn_on", "data_template": {"entity_id": "switch.boiler"}})
bad("service_template", "service_template", {"service_template": "{{ 'lock.unlock' }}", "entity_id": "lock.door"})
bad("service_template поруч з умовою", "service_template", {"condition": "state", "service_template": "lock.unlock"})
bad("закрите у змінних скрипта", "захистив", {"action": "script.night", "data": {"target": "switch.boiler"}})
bad("ворота у змінних script.turn_on", "ворота", {"action": "script.turn_on", "target": {"entity_id": "script.night"}, "data": {"variables": {"what": ["light.hall", "cover.gate"]}}})
bad("дія пристрою з невідомою сутністю", "немає в реєстрі", {"device_id": "d", "domain": "switch", "type": "turn_on", "entity_id": "nope"})
ha.conf[("script", "any")] = {"alias": "Будь-що", "sequence": [{"action": "switch.turn_on", "target": {"entity_id": "{{ target }}"}}]}
bad("скрипт, що вмикає будь-що за параметром", "шаблон", {"action": "script.any", "data": {"target": "x"}})
nocall("скрипт, що вмикає будь-що за параметром", "шаблон", service="script.any")
ha.conf[("automation", "9")] = {"id": "9", "alias": "Гріти", "triggers": base["triggers"], "actions": [{"action": "switch.turn_on", "target": {"entity_id": "switch.boiler"}}]}
bad("увімкнути автоматизацію, що чіпає закрите", "захистив", {"action": "automation.turn_on", "target": {"entity_id": "automation.x9"}})
nocall("увімкнути автоматизацію, що чіпає закрите", "захистив", service="automation.turn_on", entities="automation.x9")
nocall("перемкнути її ж", "захистив", service="automation.toggle", entities="automation.x9")
try: P("ha_call", service="automation.turn_on", entities="automation.x1"); P("ha_call", service="automation.turn_off", entities="automation.x9"); check("звичайну автоматизацію ввімкнути можна, а ту — вимкнути", True)
except h.HaToolError as e: check("звичайну автоматизацію ввімкнути можна (%s)" % e, False)
check("дії плагінів: закрите, вкладене й невидиме", "захистив" in (h.call_problem(fac, "switch.turn_on", ["switch.boiler"], {}) or "") and "шаблон" in (h.call_problem(fac, "script.turn_on", ["script.any"], {}) or "")
      and "захистив" in (h.call_problem(fac, "script.night", [], {"x": "switch.boiler_2"}) or "") and h.call_problem(fac, "light.turn_on", ["light.hall"], {}) is None
      and h.call_problem(fac, "Script.Turn_On", ["script.night"], {}) is None)
st0 = h._states; h._states = lambda: (_ for _ in ()).throw(OSError("down"))
check("дії плагінів: без Home Assistant — відмова, а не вгадування", "не відповів" in (h.call_problem(fac, "switch.turn_on", ["switch.lamp"], {}) or ""))
h._states = st0
# другий прохід рецензента
bad("номер закритої сутності в реєстрі замість id", "захистив", {"action": "switch.turn_on", "target": {"entity_id": "regboiler"}})
bad("номер у реєстрі в списку", "захистив", {"action": "switch.turn_on", "target": {"entity_id": ["switch.lamp", "regboiler"]}})
bad("номер замка в реєстрі через homeassistant", "замки", {"action": "homeassistant.turn_on", "target": {"entity_id": "0123456789abcdef0123456789abcdef"}})
bad("щось, що не є id сутності", "не id", {"action": "switch.turn_on", "target": {"entity_id": "zzz"}})
bad("склад сцени шаблоном", "шаблон", {"action": "scene.apply", "data": {"entities": "{{ {'switch.boi' ~ 'ler': 'on'} }}"}})
bad("ключ у складі сцени шаблоном", "шаблон", {"action": "scene.apply", "data": {"entities": {"{{ 'cover.' ~ 'gate' }}": "open"}}})
bad("група з новим складом", "не додає", {"action": "group.set", "data": {"object_id": "g", "entities": "{{ x }}"}})
bad("служба інтеграції із зоною", "не додає", {"action": "nuki.lock_n_go", "target": {"area_id": "hall"}})
bad("розмова замість дії", "не додає", {"action": "conversation.process", "data": {"text": "open the gate"}})
fine("запис у журнал про замок", "light.turn_on", {"action": "logbook.log", "data": {"name": "Двері", "message": "x", "entity_id": "{{ trigger.entity_id }}"}}, base["actions"][0])
NUKI = {"action": "nuki.lock_n_go", "target": {"area_id": "hall"}}
GEN = {"action": "script.any", "data": {"target": "switch.lamp"}}
ha.conf[("automation", "8")] = {"id": "8", "alias": "Людська 8", "triggers": base["triggers"], "variables": {"x": "switch.lamp"}, "actions": [GEN, NUKI, TPL]}
def no8(part, **kw): return refused(lambda: save8(**kw), part=part)
def save8(**kw): return h.mcp_plan(fac, "ha_config_save", {"kind": "automation", "id": "8", "config": {"alias": "Людська 8б", "triggers": base["triggers"], "variables": {"x": "switch.lamp"}, "actions": [GEN, NUKI, TPL], **kw}})
try: p = save8(); check("текст людини з невидимими діями агент може правити в іншому місці — із застереженнями", "інтеграції" in p[4] and "раніше" in p[4])
except h.HaToolError as e: check("текст людини з невидимими діями можна правити (%s)" % e, False)
check("але не змінні, від яких залежить ціль-шаблон", no8("змінні", variables={"x": "switch.boiler"}) and no8("змінні", variables={"x": "{{ 'switch.' ~ 'boiler' }}"}))
check("ні дані скрипта, що вмикає будь-що", no8("шаблон", actions=[{"action": "script.any", "data": {"target": "{{ 'switch.' ~ 'boiler' }}"}}, NUKI, TPL]))
check("і другий, новий виклик того самого скрипта не проходить слідом за старим", no8("шаблон", actions=[GEN, {"action": "script.any", "data": {"target": "{{ t }}"}}, NUKI, TPL]))
check("і ціль служби інтеграції", no8("не додає", actions=[GEN, {"action": "nuki.lock_n_go", "target": {"area_id": "tech"}}, TPL]))
bad("дія пристрою через zwave_js без сутності", "звідси не видно", {"device_id": "d", "domain": "zwave_js", "type": "set_value", "command_class": 98})
bad("дія пристрою, на якому є закрите", "закрите", {"device_id": "dboil", "domain": "mobile_app", "type": "notify", "message": "x"})
bad("domain не рядком — відмова, а не збій", "рядком", {"device_id": "d", "domain": ["a"], "type": "x"})
bad("увімкнути ту автоматизацію через homeassistant", "захистив", {"action": "homeassistant.turn_on", "target": {"entity_id": "automation.x9"}})
nocall("увімкнути ту автоматизацію через homeassistant", "захистив", service="homeassistant.turn_on", entities="automation.x9")
check("дії плагінів: all у будь-якому регістрі, номер у реєстрі, вмикання автоматизації", all(h.call_problem(fac, *a) for a in (("switch.turn_on", ["ALL"], {}), ("switch.turn_on", ["regboiler"], {}),
      ("homeassistant.turn_on", ["automation.x9"], {}), ("homeassistant.toggle", [" Automation.X9 "], {}))))
many = ha.states_; ha.states_ = many + [st("light.l%d" % i, "on") for i in range(90)]
fine("дев'яносто ламп через all — не «вкладені виклики»", "light.turn_off", {"action": "light.turn_off", "target": {"entity_id": "all"}})
ha.states_ = many
fine("подія — із застереженням", "слухати", {"event": "my_event", "event_data": {"a": 1}}, base["actions"][0])
conf["ha.protected"].append("*.gate_relay*")
fine("запис на кшталт *.назва* не закриває шаблони в усіх доменах", "шаблон", {"action": "light.turn_on", "target": {"entity_id": "{{ trigger.entity_id }}"}})
conf["ha.protected"].remove("*.gate_relay*")
check("сцена зі скриптом, що вмикає будь-що, не зберігається", refused(h.mcp_plan, fac, "ha_config_save", {"kind": "scene", "config": {"name": "С", "entities": {"light.hall": "on", "script.any": "on"}}}, part="шаблон")
      and refused(h.mcp_plan, fac, "ha_config_save", {"kind": "scene", "config": {"name": "С", "entities": {"switch.boiler": "on"}}}, part="захистив"))
check("шаблон-заготовка (blueprint) із зоною чи номером закритого на вході", refused(h.mcp_plan, fac, "ha_config_save", {"kind": "automation", "config": {"alias": "B", "use_blueprint": {"path": "x.yaml", "input": {"where": {"area_id": "tech"}}}}}, part="захистив")
      and refused(h.mcp_plan, fac, "ha_config_save", {"kind": "automation", "config": {"alias": "B", "use_blueprint": {"path": "x.yaml", "input": {"door": "0123456789abcdef0123456789abcdef"}}}}, part="замки"))
# третій прохід
MQ = {"action": "mqtt.publish", "data": {"topic": "home/log", "payload": "x"}}
LOOP = {"repeat": {"for_each": ["switch.lamp"], "sequence": [{"action": "switch.turn_on", "target": {"entity_id": "{{ repeat.item }}"}}]}}
ha.conf[("automation", "8")] = {"id": "8", "alias": "Людська 8", "triggers": base["triggers"], "actions": [MQ, LOOP]}
def save8(**kw): return h.mcp_plan(fac, "ha_config_save", {"kind": "automation", "id": "8", "config": {"alias": "Людська 8в", "triggers": base["triggers"], "actions": [MQ, LOOP], **kw}})
try: save8(); check("текст із mqtt.publish і циклом людини правити можна", True)
except h.HaToolError as e: check("текст із mqtt.publish і циклом людини правити можна (%s)" % e, False)
check("другий mqtt.publish з іншою темою — це вже нова дія", no8("недоступна", actions=[MQ, {"action": "mqtt.publish", "data": {"topic": "zigbee2mqtt/Relay/set", "payload": "ON"}}, LOOP]))
check("і перелік, яким ходить цикл з ціллю-шаблоном, агент не міняє", no8("змінні", actions=[MQ, {"repeat": {"for_each": ["switch.lamp", "switch.boiler"], "sequence": LOOP["repeat"]["sequence"]}}]))
big = ha.states_; ha.states_ = big + [st("light.l%d" % i, "on") for i in range(70)] + [st("light.everything", "on", entity_id=["light.l%d" % i for i in range(70)])]
fine("група із сімдесяти ламп", "light.turn_off", {"action": "light.turn_off", "target": {"entity_id": "light.everything"}})
check("і для дії плагіна", h.call_problem(fac, "light.turn_off", ["light.everything"], {}) is None)
ha.states_ = big
fine("прогноз погоди у змінну", "light.turn_on", {"action": "weather.get_forecasts", "target": {"entity_id": "weather.home"}, "data": {"type": "daily"}, "response_variable": "w"}, base["actions"][0])
del ha.conf[("automation", "8")]
for k in (("automation", "7"), ("automation", "9"), ("script", "any")): del ha.conf[k]
ha.ws = ws0; h._REG = None

# --- через шлюз: схвалення й зафіксовані параметри
tmp = pathlib.Path(tempfile.mkdtemp())
gw = g.AgentGateway(fac, logging.getLogger("t"), g.Approvals(tmp / "a.json"), g.Rules(tmp / "r.json"))
n = len(ha.calls); r = gw.call("ha_call", {"service": "light.turn_off", "entities": "light.hall"}, "mcp:т")
check("шлюз: запит, а не дія", r["status"] == "approval_required" and not any("/services/light" in u for _, u, _ in ha.calls[n:]))
r = gw.decide(r["approval_id"], True, "ui"); check("шлюз: після «Дозволити» виконано", r["ok"] and ha.calls and any("/services/light/turn_off" in u for _, u, _ in ha.calls[n:]))
check("шлюз: замок відхилено текстом", refused(gw.call, "ha_call", {"service": "lock.unlock", "entities": "lock.door"}, "mcp:т", part="замки"))
conf["ha.protected"].append("light.hall"); r = None
p = gw.approvals.request("mcp:т", "ha_call", {"service": "light.turn_on", "entities": ["light.hall"], "data": {}}, "t", "t", "", "confirm")[0]
r = gw.decide(p["id"], True, "ui"); check("захист, доданий після запиту, діє", r["ok"] is False and "захистив" in r["result"])


# --- чернетка без запису (AH-233)
import datetime
now = datetime.datetime.now(datetime.timezone.utc); conf["ha.protected"].remove("light.hall")
req = ha.request
def hist(method, path, body=None, timeout=20):
    if path.startswith("/api/history/"):
        return [[{"entity_id": "binary_sensor.motion", "state": s, "last_changed": (now - datetime.timedelta(hours=t)).isoformat()} for t, s in ((9, "off"), (8, "on"), (7, "off"), (3, "on"))]]
    return req(method, path, body, timeout)
ha.request = hist; ha.calls.clear(); n_rows = len(rows)
draft = {"alias": "Чернетка", "triggers": [{"trigger": "state", "entity_id": "binary_sensor.motion", "to": "on"}], "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.room"}}]}
r = R("ha_config_check", kind="automation", config=draft)
check("a draft is checked: what it would create and how often it would have run", r["ok"] and "Створити" in r["what"] and "разів: 2 " in r["changes"] and "умови не враховано" in r["changes"])
check("…and nothing is written, asked or journalled", all(m == "GET" for m, *_ in ha.calls) and len(rows) == n_rows and not gw.approvals.pending())
check("a draft beyond Mozok's limits is refused the same way as a save", refused(h.mcp_read, fac, "ha_config_check", {"kind": "automation", "config": {**draft, "actions": [{"action": "lock.unlock"}]}}, part="замки"))
P("ha_config_save", kind="automation", config=draft); check("the owner's request carries the same line", "ⓘ За останні " in P("ha_config_save", kind="automation", config=draft)[4])
one = ha.conf[("automation", "1")]
check("a change that keeps the triggers has no such line", "ⓘ" not in P("ha_config_save", kind="automation", id="1", config={**one, "alias": "Інша назва"})[4])
def nohist(method, path, *a, **k):
    if path.startswith("/api/history/"): raise OSError("x")
    return req(method, path, *a, **k)
ha.request = nohist
check("no history: the draft is still checked", R("ha_config_check", kind="automation", config=draft)["ok"]); ha.request = req

print(f"{ok} ok, {fail} fail"); raise SystemExit(bool(fail))

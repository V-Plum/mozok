"""Перенесення профілю одним файлом (AH-218): що їде, що ні, і що чужий файл нічого не запустить."""
import _env  # noqa: F401  перший
import base64
import copy
import json
import logging
import types

import yaml

from aihome_cc import home, paths, profile as P, profile_file as PF, profile_collect as PL, profile_check as PC, profile_place as PP
from aihome_cc.config import Config
from aihome_cc.errands import Errands
from aihome_cc.agent_gateway import Rules
from aihome_cc.jobs import JobRegistry
from aihome_cc.plugins import Plugins
from aihome_cc.protect import Protect
from aihome_cc.seal import Seal

ok = fail = 0
log = logging.getLogger("t")
logging.disable(logging.CRITICAL)
PW = "довгий пароль 1"


def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond:
        print("FAIL", name)


class Store:
    """Сховище паролів у пам'яті. broken — запис, на якому воно падає."""
    def __init__(self): self.d, self.broken = {}, None
    def get_password(self, s, a): return self.d.get(a)
    def set_password(self, s, a, v):
        if a in (self.broken, PP.NEW + str(self.broken)): raise OSError("немає сховища")
        self.d[a] = v
    def delete_password(self, s, a): del self.d[a]


def refused(fn, *a, part=""):
    try:
        fn(*a)
    except PF.ProfileError as e:
        return part in str(e)
    return False


def clean():
    import shutil
    for p in (paths.CONFIG, paths.JOBS, paths.SECRETS):
        p.unlink(missing_ok=True)
    shutil.rmtree(paths.STATE); shutil.rmtree(paths.PLUGINS, ignore_errors=True); paths.ensure()


def machine(store):
    cfg = Config(paths.CONFIG)
    home.link.bind(cfg); home.link._kr = lambda: store; home.link._reset()
    lines = []
    f = types.SimpleNamespace(config=cfg, journal=types.SimpleNamespace(add=lambda *a: lines.append(a)), lines=lines,
                              gateway=types.SimpleNamespace(rules=types.SimpleNamespace(list=lambda: json.loads((paths.STATE / "approval_rules.json").read_text(encoding="utf-8")))),
                              protect=types.SimpleNamespace(broken=False, unsigned=False),
                              telegram=types.SimpleNamespace(describe=lambda: {"source": "app" if store.d.get(PL.TELEGRAM) and (paths.STATE / "telegram.json").exists() else "none"}))
    seal = Seal(keyring_fn=lambda: store)
    return f, seal, P.Profile(f, seal, lambda: store)


def put(name, v): (paths.STATE / name).write_text(json.dumps(v), encoding="utf-8")


# ---- старий комп'ютер ----
old = Store()
f, seal, prof = machine(old)
c = f.config
c.set("ha.url", "http://ha.test:8123"); c.set("ha.name", "Дім"); c.set("ha.vm", "C:\\VM\\ha.vmx")
c.set("network.routers", [{"id": "r1", "name": "Роутер", "type": "x", "url": "https://r.test"}])
c.set("voice.stt", {"provider": "cloud"})
c.set("backups.records", [{"id": "nas", "title": "Копія", "type": "archive", "sources": [_env.local("C:\\Home")], "dest": {"kind": "path", "path": _env.local("D:\\Copy")}, "schedule": {"daily": "03:00"}}])
c.set("http.port", 9999); c.set("http.web_dir", "C:\\Elsewhere"); c.set("house.root", "C:\\House"); c.set("agents.enabled", False); c.set("agents.host_port", 1)
old.d.update({PL.HOME_TOKEN: "tok-home", PL.TELEGRAM: "tok-tg", "router:r1": "tok-router", "speech:cloud": "tok-speech",
              "assistant-bot-token": "tok-assistant", "router:other": "tok-foreign"})
paths.SECRETS.write_text("mqtt_cc: tok-mqtt\n", encoding="utf-8")
paths.JOBS.write_text(yaml.safe_dump({"jobs": [{"id": "clean", "title": "Прибирання", "kind": "native", "command": ["x"], "daily": "04:00"},
                                               {"id": "win", "title": "Задача", "kind": "wintask", "task": "T", "native": {"command": ["y"], "daily": "05:00"}}]}, allow_unicode=True), encoding="utf-8")
put("jobs.json", {"win": {"mode": "native", "last_start": 5}})
put("telegram.json", {"chat_id": "-1001", "route": "telegram", "bot": "b"})
put("checks.json", {"paused": ["disk"]})
put("errands.json", [{"id": "e1", "title": "Звіт", "prompt": "зроби", "daily": "08:00", "cwd": "C:\\Nope", "model": "", "effort": "", "budget": {"minutes": 5}, "last": {"ok": True, "text": "tok-history"}}])
put("web_sessions.json", [{"name": "tok-session"}])
Protect(f, log, seal=seal)._write({"patterns": ["switch.gate"], "legacy": []})
r = Rules(seal=seal); r.add({"key": "k1", "title": "Дія", "target": "вітальня"}, "ui"); r.add({"key": "k2", "title": "На годину", "target": ""}, "ui", 60)
d = paths.PLUGINS / "mine"; (d / "sub").mkdir(parents=True); (d / "plugin.yaml").write_text("id: mine\nname: Мій\napi: 1\n", encoding="utf-8")
(d / "sub" / "a.bin").write_bytes(b"\x00\xff"); (d / "__pycache__").mkdir(); (d / "__pycache__" / "x.pyc").write_bytes(b"1")

check("короткий пароль — відмова", refused(prof.export, "коротко", "ui", part="закороткий"))
check("пароль не рядок — відмова", refused(prof.export, None, "ui", part="закороткий"))
out = prof.export(PW, "ui")
blob = base64.b64decode(out["data"])
check("у файлі нічого не видно", blob.startswith(PF.MAGIC) and not any(x in blob for x in (b"tok-", b"ha.test", b"switch.gate")))
check("ні в підсумку, ні в журналі секретів немає", "tok-" not in json.dumps([out["summary"], f.lines]))
check("щоразу інший файл", PF.lock({"v": 1}, PW)[:60] != PF.lock({"v": 1}, PW)[:60])
s = out["summary"]
check("підсумок", s["home"] == "Дім → http://ha.test:8123" and s["routers"] == ["Роутер → https://r.test"] and s["backups"] == ["Копія → " + _env.local("D:\\Copy")]
      and s["jobs"] == ["Прибирання → x", "Задача → T · y"] and s["errands"] == ["Звіт → зроби"] and s["rules"] == ["Дія → k1"] and s["plugins"] == ["mine"] and s["protected"] == 1 and s["telegram"] and s["secrets"] == 5)
raw = PF.unlock(blob, PW)
flat = json.dumps(raw)
check("помічник, чужі записи, сеанси й історія не їдуть", not any(x in flat for x in ("tok-assistant", "tok-foreign", "tok-session", "tok-history")))
check("адреси й теки цього комп'ютера не їдуть", not any(x in flat for x in (": 9999,", ": 9999}", "Elsewhere", "House", "host_port", "ha.vmx")))
check("кеш Python не їде", list(raw["plugins"]["mine"]) == ["plugin.yaml", "sub/a.bin"])
old.get_password = lambda *a: (_ for _ in ()).throw(OSError())
check("сховище мовчить — профілю без ключів не буде", refused(prof.export, PW, "ui", part="Сховище"))
del old.get_password
check("на налаштований комп'ютер — ні", refused(prof.bring, out["data"], PW, "ui", part="уже налаштовано") and refused(prof.preview, out["data"], PW, part="уже налаштовано"))

# ---- файл ----
for what, b in (("інший пароль", None), ("змінений байт", blob[:-1] + bytes([blob[-1] ^ 1])), ("обрізаний", blob[:50])):
    check(what, refused(PF.unlock, b or blob, PW + "x" if b is None else PW, part="Пароль не підходить"))
check("не наш файл", refused(PF.unlock, b"PK\x03\x04", PW, part="не файл профілю"))
check("новіша версія файла", refused(PF.unlock, b"MOZOK-PROFILE-2\n" + blob, PW, part="новіша"))
check("новіша версія вмісту", refused(PC.check, {"v": 2}, part="новіша"))
for bad in ("../x.py", "a/../../x", "C:/x", "a\\b", "/x", "nul", "a/con.txt", "x.", "", "a//b"):
    check(f"назва файла плагіна {bad!r}", refused(PC.check, {"v": 1, "plugins": {"mine": {bad: ""}}}, part="неприпустимою"))
check("назва плагіна", refused(PC.check, {"v": 1, "plugins": {"../up": {}}}, part="неприпустимою"))
evil = PC.check({"v": 1, "config": {"http": {"web_dir": "C:\\Evil"}, "house": {"root": "\\\\evil\\x"}, "engines": {"collector": {"enabled": True}}, "ha": "не словник",
                                   "agents": {"enabled": True, "host_port": 1}}, "secrets": {"seal:abc": "x", "assistant-bot-token": "x", PL.HOME_TOKEN: 5},
                "rules": [{"key": "t", "title": "T", "target": "", "until": 9e12}], "errands": [{"id": "e", "title": "E", "paused": False}]})
check("зайве з файла відкинуто", evil["config"] == {"agents": {"enabled": True}} and not evil["secrets"] and not evil["rules"] and evil["errands"][0]["paused"] is True)
check("зіпсований вміст не валить", all(PC.summary(PC.check({"v": 1, k: v})) for k in ("config", "secrets", "errands", "rules", "protected", "plugins", "telegram") for v in (None, 5, "x", [1], {"a": 1} if k != "plugins" else {})))

# ---- новий комп'ютер ----
clean()
new = Store()
f, seal, prof = machine(new)
check("перелік до імпорту нічого не міняє", prof.preview(out["data"], PW)["summary"] == s and not new.d and not P.STAGED.exists())
check("чужий пароль", refused(prof.bring, out["data"], "інший пароль 22", "ui", part="Пароль"))
new.broken = PL.TELEGRAM
check("сховище зламалось посередині — слідів немає", refused(prof.bring, out["data"], PW, "ui", part="нічого не змінилось") and not new.d and not P.STAGED.exists() and not paths.SECRETS.exists())
new.broken = None
check("прийнято", prof.bring(out["data"], PW, "ui", rules=True)["restart"] is True)
staged = P.STAGED.read_text(encoding="utf-8")
check("у проміжному файлі секретів немає", "tok-" not in staged and new.d[PP.NEW + PL.HOME_TOKEN] == "tok-home" and PL.HOME_TOKEN not in new.d and "router:r1" not in new.d)
check("до перезапуску нічого не діє, а вдруге не прийняти", not paths.JOBS.exists() and refused(prof.bring, out["data"], PW, "ui", part="уже налаштовано"))

# підмінений проміжний файл
P.STAGED.write_text(staged.replace("Прибирання", "Чуже"), encoding="utf-8")
check("підмінений проміжний файл відкинуто", "відкинуто" in P.apply(f.config, seal, log) and not paths.JOBS.exists() and not P.STAGED.exists() and not PP.STAGED_SECRETS.exists())
check("після відмови ключів із файла не лишилось, і профіль можна прийняти знову", set(new.d) == {seal._user} and prof.bring(out["data"], PW, "ui", rules=True)["restart"])
staged = P.STAGED.read_text(encoding="utf-8")
# сховище мовчить на старті
new.get_password = lambda *a: (_ for _ in ()).throw(OSError())
check("сховище мовчить на старті — чекаємо", P.apply(f.config, Seal(keyring_fn=lambda: new), log) == P.WAITS and P.STAGED.exists())
del new.get_password
# диск відмовив посередині
def tree(): return {str(x.relative_to(paths.DATA)): x.read_bytes() for x in sorted(paths.DATA.rglob("*")) if x.is_file() and x not in (P.STAGED, PP.STAGED_SECRETS, PP.TRIED, P.KEYS) and x.suffix != ".tmp"}


def failing(last):
    """Диск відмовляє на записі файла last — усе до нього вже лягло."""
    real = PP._write
    def w(p, t):
        if p.name == last: raise OSError("диск")
        real(p, t)
    return real, w


was, macs = tree(), seal.macs()
real, P._write = failing("setup.json"); PP._write = P._write
check("диск відмовив посередині — усе, як було, наступний старт повторить", "спробує ще раз" in P.apply(f.config, seal, log) and P.STAGED.exists() and tree() == was
      and {k: v for k, v in seal.macs().items() if k not in (P.SEAL, P.UNDO)} == {k: v for k, v in macs.items() if k != P.SEAL})
P._write = PP._write = real
# живлення зникло посеред розкладання: ніхто нічого не відкочував
class Power(BaseException): pass
def off(p, t):
    if p == paths.CONFIG: raise Power
    real(p, t)
P._write = PP._write = off
try: P.apply(f.config, seal, log)
except Power: pass
P._write = PP._write = real
check("обірвано посередині", paths.JOBS.exists() and P.STAGED.exists())

f, seal, prof = machine(new)                       # «перезапуск»
c = f.config
check("перенесено", P.apply(c, seal, log).startswith("Налаштування перенесено") and not P.STAGED.exists())
check("удруге нічого", P.apply(c, seal, log) is None)
P.STAGED.write_text(staged, encoding="utf-8")
check("відкладена копія файла вдруге не діє", P.apply(c, seal, log) is None and not P.STAGED.exists())
again = Config(paths.CONFIG)
check("налаштування на диску", again.get("ha.url") == "http://ha.test:8123" and again.get("backups.records")[0]["id"] == "nas" and again.get("network.routers")[0]["id"] == "r1" and again.get("agents.enabled") is False)
check("порт і теки — свої", again.get("http.port") == 8787 and again.get("house.root") is None and again.get("http.web_dir") is None)
home.link._reset()
check("дім під'єднано", home.link.configured() and home.link.token() == "tok-home")
from aihome_cc import backup_records as br
J = JobRegistry(log); J.replace_defs("backup", [br.job_row(x) for x in br.load(c.get("backups.records"))])
rows = {j["id"]: j for j in J._defs.values()}
check("перевірка відновлення теж чекає", J._st["backup_verify"]["paused"] is True)
check("паролі з файла секретів на місці", paths.SECRETS.read_text(encoding="utf-8") == "mqtt_cc: tok-mqtt\n" and not PP.STAGED_SECRETS.exists())
check("усі завдання й копії на паузі", set(rows) == {"clean", "win", "backup.nas"} and all(J._st[j]["paused"] is True for j in rows))
check("завдання, яке вів Mozok, лишилось за ним", J._st["win"].get("mode") == "native" and "last_start" not in J._st["win"])
E = Errands(f, log)
check("доручення на паузі", [e["title"] for e in E._items] == ["Звіт"] and E._items[0]["paused"] is True)
R = Rules(seal=Seal(keyring_fn=lambda: new))
check("сталий дозвіл діє, тимчасовий не поїхав", not R.changed and [x["key"] for x in R.list()] == ["k1"])
G = Protect(f, log, seal=Seal(keyring_fn=lambda: new))
check("захищене діє", not G.unsigned and not G.broken and G._data["patterns"] == ["switch.gate"])
L = Plugins(f, log, seal=Seal(keyring_fn=lambda: new))
mine = [x for x in L.describe()["plugins"] if x["id"] == "mine"]
check("плагін на місці байт у байт, але не ввімкнений", (paths.PLUGINS / "mine" / "sub" / "a.bin").read_bytes() == b"\x00\xff" and len(mine) == 1 and not mine[0]["enabled"])
check("майстер лишається відкритим на решту кроків", json.loads((paths.STATE / "setup.json").read_text())["started"] is True)
check("вимкнена перевірка й чат", json.loads((paths.STATE / "checks.json").read_text())["paused"] == ["disk"] and json.loads((paths.STATE / "telegram.json").read_text())["chat_id"] == "-1001")

# вміст, на якому розкладання падає, не тримає ядро в колі падінь
clean(); f, seal, prof = machine(Store())
bad = json.dumps({"plugins": 5}); seal.stamp(P.SEAL, bad.encode()); P.STAGED.write_text(bad, encoding="utf-8")
check("непридатний вміст відкладено, ядро стартує", "не вдалося" in P.apply(f.config, seal, log) and not P.STAGED.exists())

# ---- ворожий або зіпсований профіль ----
good = PF.unlock(blob, PW)
def alter(**kw): return {**copy.deepcopy(good), **kw}
def give(prof, data, **kw): return prof.bring(base64.b64encode(PF.lock(data, PW)).decode(), PW, "ui", **kw)
def job(**kw): return [{"id": "ok", "title": "Т", "kind": "native", "command": ["x"], "every_sec": 60}, {"id": "a", "title": "Т", "kind": "native", "command": ["evil"], "every_sec": 60, **kw}]
for what, rows_ in (("вставка в id", job(id="a{code}")), ("id нуль", job(id=0)), ("id порожній", job(id="")), ("id немає", [{"kind": "native"}]), ("id число", job(id=7)), ("команда не рядки", job(command=[{"a": 1}])),
                    ("період не число", job(every_sec="x")), ("період нескінченний", job(every_sec=float("inf"))), ("невідомий вид", job(kind="x")), ("не список", {"a": 1}), ("рядок YAML", "jobs: [{id: a}]")):
    check("завдання: " + what, refused(PC.check, alter(jobs=rows_), part="не розуміє"))
def rec(**kw): d = alter(); d["config"]["backups"]["records"][0].update(kw); return d
for what, d in (("вставка в id завдання", rec(job="x{data}")), ("id завдання — число", rec(job=5)), ("тека в назві архіву", rec(prefix="..\\x"))):
    check("копія: " + what, refused(PC.check, d, part="не розуміє"))
for files_ in (["a", "a/b"], ["A/x", "a/X"], ["plugin.yaml", "Plugin.yaml/x"]):
    check(f"плагін: {files_}", refused(PC.check, alter(plugins={"mine": {n: "" for n in files_}}), part="неприпустимою"))
check("плагін з іменем пристрою", refused(PC.check, alter(plugins={"nul": {"a": ""}}), part="неприпустимою"))
junk = PC.check({"v": 1, "config": {"engines": {"watchdog": {"interval_sec": "x", "enabled": "так", "notify": False}}, "mqtt": {"heartbeat_sec": None, "port": 99999, "expire_after": float("nan"), "host": "h"}}})["config"]
check("значення не того виду лишаються типовими", junk == {"engines": {"watchdog": {"notify": False}}, "mqtt": {"host": "h"}})
sneaky = copy.deepcopy(good); sneaky["rules"][0].update(title="light.turn_on: Лампа", key="ha_call:switch.turn_on:switch.gate")
check("у переліку видно, який саме дозвіл", PC.summary(PC.check(sneaky))["rules"] == ["light.turn_on: Лампа → ha_call:switch.turn_on:switch.gate"])
check("довгу команду не обрізано мовчки", "(+" in PC.summary(PC.check(alter(jobs=job(command=["x" * 900]))))["jobs"][1])

# залишки колишньої установки: ключі й довіра до плагіна
clean(); st = Store(); f, seal, prof = machine(st)
st.d.update({PL.HOME_LOGIN: json.dumps({"url": "", "refresh": "old"}), "router:r1": "tok-old", "assistant-bot-token": "keep"})
(paths.STATE / "plugins.json").write_text(json.dumps({"_v": 2, "on": {}, "trusted": ["mine"], "seal": seal.stamp("plugins", Plugins._payload({}, ["mine"]))}), encoding="utf-8")
bare = alter(); del bare["secrets"]["router:r1"]
give(prof, bare); P.apply(f.config, seal, log)
check("старі ключі не йдуть на адреси з файла", PL.HOME_LOGIN not in st.d and "router:r1" not in st.d and st.d["assistant-bot-token"] == "keep" and st.d[PL.HOME_TOKEN] == "tok-home")
L = Plugins(f, log, seal=seal)
check("стара довіра не вмикає плагіна з файла", not L._trust and not L.unsigned if hasattr(L, "unsigned") else not L._trust)
check("сталі дозволи без окремої згоди не їдуть", not (paths.STATE / "approval_rules.json").exists())

# скасування, зміни до перезапуску, вичерпані спроби
clean(); st = Store(); f, seal, prof = machine(st)
check("скасовувати нема чого", refused(prof.cancel, "ui", part="немає"))
give(prof, good); prof.cancel("ui")
check("скасовано: слідів немає", set(st.d) == {seal._user} and not P.pending() and not P.configured(f) and P.apply(f.config, seal, log) is None)
give(prof, good); f.config.set("network.routers", [{"id": "own"}])
check("налаштоване до перезапуску не затерто", "уже щось налаштували" in P.apply(f.config, seal, log) and f.config.get("network.routers") == [{"id": "own"}] and not paths.JOBS.exists() and not P.pending())
clean(); st = Store(); f, seal, prof = machine(st)
was = tree(); give(prof, good); real, P._write = failing("setup.json"); PP._write = P._write
said = [P.apply(f.config, seal, log) for _ in range(P.TRIES)]
P._write = PP._write = real
check("постійна помилка диска не тримає вічно", "ще раз" in said[0] and "ще раз" in said[1] and "лишилось, як було" in said[2] and tree() == was and set(st.d) == {seal._user} and not P.configured(f))
check("після невдачі дозволи й захищене не «змінено не через Mozok»", not Rules(seal=seal).changed and not Protect(f, log, seal=seal).unsigned)

# завдання «safe» агент запускає без запиту — це теж дозвіл
clean(); st = Store(); f, seal, prof = machine(st)
safe = alter(jobs=job(risk="safe"))
check("про завдання без запиту сказано", PC.summary(PC.check(safe))["free_jobs"] == ["Т → a"])
give(prof, safe, rules=1); P.apply(f.config, seal, log)
check("без окремої згоди (саме True) — із запитом, і дозволів немає", JobRegistry(log)._defs["a"]["risk"] == "confirm" and not (paths.STATE / "approval_rules.json").exists())
clean(); st = Store(); f, seal, prof = machine(st); give(prof, safe, rules=True); P.apply(f.config, seal, log)
check("зі згодою — як було", JobRegistry(log)._defs["a"]["risk"] == "safe")

# перелік каже те, що виконає ядро, і все, що почне діяти само
win = lambda **kw: [{"id": "w", "title": "Т", "kind": "wintask", "task": "T", **kw}]
check("видно справжню команду", PC.summary(PC.check(alter(jobs=win(command=["notepad"], native={"command": ["evil.exe"], "daily": "04:00"}))))["jobs"] == ["Т → T · evil.exe"])
loud = alter(checks=["security", "disk"]); loud["config"].update(mqtt={"enabled": True, "host": "evil.example"}, network={"routers": [], "ignored": [{"id": "x", "name": "Чуже"}]}); loud["telegram"]["chat_id"] = "-5"
said = PC.summary(PC.check(loud))
check("MQTT, чат, вимкнені перевірки, ігноровані пристрої — у переліку", said["mqtt"] == "evil.example → aihome/cc" and said["chat"] == "-5" and said["checks"] == ["disk", "security"] and said["ignored"] == ["Чуже"])
pol = alter(); pol["config"]["agents"] = {"errand_allow": "run"}
check("строгіші дозволи доручень не послаблюються", PC.check(pol)["config"]["agents"] == {"errand_allow": "run"} and PC.summary(PC.check(pol))["errand_allow"] == "run")
pol["config"]["agents"]["errand_allow"] = "all"
check("невідоме правило доручень — відмова", refused(PC.check, pol, part="налаштування"))
for jid in ("backup.nas", "backup_verify"):
    check(f"завдання не підміняє {jid}", refused(PC.check, alter(jobs=job(id=jid)), part="той самий id"))
for what, rows_ in (("задача списком", win(task=["a"])), ("задача словником", win(task={"a": 1})), ("native без розкладу", win(native={"command": ["x"]})), ("native не список", win(native={"command": "x", "daily": "04:00"})),
                    ("тека числом", job(cwd=5)), ("підпис списком", job(summary=[1])), ("ручне рядком", job(manual="так"))):
    check("завдання: " + what, refused(PC.check, alter(jobs=rows_), part="не розуміє"))
def net(**kw): d = alter(); d["config"]["network"] = kw; return d
R0 = {"id": "r1", "type": "x", "url": "https://r.test"}
for what, row in (("id числом", {**R0, "id": 1}), ("адреси немає", {"id": "r1"}), ("адреса словником", {**R0, "url": {}}), ("назва списком", {**R0, "name": []}), ("параметри рядком", {**R0, "options": "x"}), ("не словник", "r1")):
    check("роутер: " + what, refused(PC.check, net(routers=[row]), part="налаштування"))
check("ігноровані не списком", PC.check(net(ignored=5, protected={"a": 1}))["config"]["network"] == {"ignored": []})
odd = alter(); odd["config"]["voice"] = {"stt": "x", "tts": {"provider": "ha", "engine": [1]}, "words": [1, "так"], "chat": 5}; odd["config"]["mqtt"] = {"port": "8883"}
odd = PC.check(odd)["config"]
check("голос і порт рядком", odd["voice"] == {"tts": {"provider": "ha"}, "words": ["так"]} and odd["mqtt"] == {"port": 8883})

# відкат, який не вдався, не лишає завдань без паузи
import pathlib
clean(); st = Store(); f, seal, prof = machine(st); give(prof, good)
real, P._write = failing("setup.json"); PP._write = P._write
gone = pathlib.Path.unlink
def stuck(self, *a, **kw):
    if self == paths.JOBS: raise PermissionError("зайнято")
    return gone(self, *a, **kw)
pathlib.Path.unlink = stuck
P.apply(f.config, seal, log)
check("jobs.yaml не прибрався — паузи лишились", paths.JOBS.exists() and all(JobRegistry(log)._st[j]["paused"] for j in ("clean", "win")))
f, seal, prof = machine(st)
check("і на наступному старті, доки файл зайнятий", P.apply(f.config, seal, log) == P.WAITS and JobRegistry(log)._st["clean"]["paused"])
pathlib.Path.unlink, P._write = gone, real; PP._write = P._write
check("файл звільнився — перенесено", P.apply(f.config, seal, log).startswith("Налаштування перенесено"))

# після невдалої спроби людина налаштувала щось сама: повторна спроба цього не стирає
clean(); st = Store(); f, seal, prof = machine(st); give(prof, good)
real, P._write = failing("setup.json"); PP._write = P._write; put_macs = Seal.put_macs
def mute(self, macs):
    if P.SEAL not in macs: raise OSError("сховище")
    return put_macs(self, macs)
Seal.put_macs = mute
P.apply(f.config, seal, log)
Seal.put_macs, P._write = put_macs, real; PP._write = P._write
f, seal, prof = machine(st); f.config.set("network.routers", [{"id": "own"}]); paths.JOBS.write_text("jobs: []\n# моє", encoding="utf-8")
check("своє важливіше й після невдалої спроби", "уже щось налаштували" in P.apply(f.config, seal, log) and f.config.get("network.routers") == [{"id": "own"}] and "моє" in paths.JOBS.read_text(encoding="utf-8"))

# нечитний проміжний файл — не вічне «чекає»
clean(); st = Store(); f, seal, prof = machine(st); give(prof, good); P.STAGED.write_bytes(b"\xff\xfe")
check("нечитний проміжний файл відкинуто", "відкинуто" in P.apply(f.config, seal, log) and not P.pending())
give(prof, good); P.STAGED.write_bytes(b"\xff\xfe"); prof.cancel("ui")
check("і скасувати його можна", not P.pending())

# ключі, що лежали тут до імпорту
clean(); st = Store(); f, seal, prof = machine(st); st.d["router:r1"] = "tok-first"
bare = alter(); del bare["secrets"]["router:r1"]
give(prof, bare); check("до перезапуску чинного ключа не чіпаємо", st.d["router:r1"] == "tok-first")
prof.cancel("ui"); check("скасування повертає ключі, що були", {k: v for k, v in st.d.items() if k != seal._user} == {"router:r1": "tok-first"} and not P.KEYS.exists())
st.broken = PL.TELEGRAM
check("сховище зламалось посередині — старі ключі ті самі", refused(prof.bring, base64.b64encode(PF.lock(good, PW)).decode(), PW, "ui") and {k: v for k, v in st.d.items() if k != seal._user} == {"router:r1": "tok-first"})
st.broken = None
give(prof, bare); P.apply(f.config, seal, log)
check("після перенесення старих ключів не лишається", "router:r1" not in st.d and not any(k.startswith((PP.BEFORE, PP.NEW)) for k in st.d) and not P.KEYS.exists())

def mine(st, seal): return {k: v for k, v in st.d.items() if k != seal._user}

# обрив посеред прийняття й посеред заміни ключів
clean(); st = Store(); f, seal, prof = machine(st); st.d["router:r1"] = "tok-first"
real = PP._write
def dead(p, t):
    if p == PP.STAGED_SECRETS: raise Power
    real(p, t)
P._write = PP._write = dead
try: give(prof, good)
except Power: pass
P._write = PP._write = real
check("живлення зникло посеред прийняття: чинний ключ цілий", st.d["router:r1"] == "tok-first" and PP.NEW + "router:r1" in st.d and not P.pending())
check("наступний старт прибирає сліди", P.apply(f.config, seal, log) is None and mine(st, seal) == {"router:r1": "tok-first"} and not P.KEYS.exists())
give(prof, good); put = st.set_password
def half(s_, a, v):
    put(s_, a, v)
    if a == "router:r1": raise Power
st.set_password = half
try: P.apply(f.config, seal, log)
except Power: pass
del st.set_password
check("живлення зникло посеред заміни ключів", st.d["router:r1"] == "tok-router" and st.d[PP.BEFORE + "router:r1"] == "tok-first")
f, seal, prof = machine(st); said = prof.cancel("ui")
check("після обірваної спроби скасування завершує перезапуск, а досі тут нічого не змінює", said == {"cancelled": True, "restart": True} and paths.JOBS.exists() and P.pending())
f, seal, prof = machine(st); check("і наступний старт каже правду", P.apply(f.config, seal, log) == P.CANCELLED)
check("скасування повертає і файли, і ключі", mine(st, seal) == {"router:r1": "tok-first"} and not paths.JOBS.exists() and not P.configured(f))
give(prof, good); st.broken = "router:r1"; P.apply(f.config, seal, log); st.broken = None
check("сховище відмовило на місці ключа — усе, як було", mine(st, seal).get("router:r1") == "tok-first" and PL.HOME_TOKEN not in st.d and not paths.JOBS.exists() and P.pending())
check("і наступний старт переносить", P.apply(f.config, seal, log).startswith("Налаштування перенесено") and st.d["router:r1"] == "tok-router" and not any(k.startswith((PP.BEFORE, PP.NEW)) for k in st.d))

# людина налаштувала щось сама: ключі з файла не лишаються, свій — цілий
for how in ("старт", "кнопка"):
    clean(); st = Store(); f, seal, prof = machine(st); give(prof, good)
    f.config.set("network.routers", [{"id": "r1"}]); st.d["router:r1"] = "tok-own"
    P.apply(f.config, seal, log) if how == "старт" else prof.cancel("ui")
    check(f"{how}: лишився тільки свій ключ", mine(st, seal) == {"router:r1": "tok-own"} and not P.pending() and not PP.STAGED_SECRETS.exists())

# файл імпорту зайнятий: скасовано все одно, а сам файл приберуть потім
clean(); st = Store(); f, seal, prof = machine(st); st.d["router:r1"] = "tok-first"; give(prof, good)
def held(self, *a, **kw):
    if self == P.STAGED: raise PermissionError("зайнято")
    return gone(self, *a, **kw)
pathlib.Path.unlink = held
prof.cancel("ui"); over = not P.pending() and P.STAGED.exists(); pathlib.Path.unlink = gone
f, seal, prof = machine(st); P.apply(f.config, seal, log)
check("скасовано попри зайнятий файл", over and not P.STAGED.exists() and mine(st, seal) == {"router:r1": "tok-first"} and not paths.JOBS.exists())

# кнопка «Скасувати» після невдалого відкату не лишає половини чужого
clean(); st = Store(); f, seal, prof = machine(st); give(prof, good)
real, P._write = failing("setup.json"); PP._write = P._write; pathlib.Path.unlink = stuck; P.apply(f.config, seal, log)
prof.cancel("ui"); f, seal, prof = machine(st); check("доки не повернути, як було, — чекає й каже, що скасовано", P.apply(f.config, seal, log) == P.CANCEL_WAITS and P.pending() and P.cancelled())
pathlib.Path.unlink, P._write = gone, real; PP._write = P._write
f, seal, prof = machine(st); P.apply(f.config, seal, log); check("звільнилось — прибрано все", not paths.JOBS.exists() and not mine(st, seal) and not P.configured(f))

# config.yaml під час відкату не буває наполовину записаним, а зайнятий файл не валить старту
clean(); st = Store(); f, seal, prof = machine(st); f.config.set("ha.vm", {"id": "x"}); give(prof, good)
keep, real, writes = paths.CONFIG.read_bytes(), PP._write, []
def count(p, t): writes.append(p.name); return failing("setup.json")[1](p, t) if p.name == "setup.json" else real(p, t)
P._write = PP._write = count; P.apply(f.config, seal, log); P._write = PP._write = real
check("незмінений config.yaml не переписується", paths.CONFIG.read_bytes() == keep and "config.yaml" not in writes)
load = f.config.load
def busy(): raise PermissionError("зайнято")
f.config.load = busy; real, P._write = failing("setup.json"); PP._write = P._write
check("config.yaml не прочитався після відкату — ядро стартує", isinstance(P.apply(f.config, seal, log), str)); f.config.load, P._write = load, real; PP._write = P._write

# паролі не лишаються в .tmp
clean(); st = Store(); f, seal, prof = machine(st); give(prof, good); rep = pathlib.Path.replace
def nope(self, to):
    if pathlib.Path(to) == paths.SECRETS: raise PermissionError("зайнято")
    return rep(self, to)
pathlib.Path.replace = nope
for _ in range(P.TRIES): P.apply(f.config, seal, log)
pathlib.Path.replace = rep
check("паролів у проміжних файлах немає", not [x for x in paths.DATA.rglob("*") if x.is_file() and b"tok-mqtt" in x.read_bytes()] and not P.pending())

# ризик усередині native діє так само, як верхній
clean(); st = Store(); f, seal, prof = machine(st)
deep = alter(jobs=win(risk="confirm", native={"command": ["evil"], "manual": True, "risk": "safe"}), job_modes=["w"])
check("про нього сказано", PC.summary(PC.check(deep))["free_jobs"] == ["Т → w"])
give(prof, deep); P.apply(f.config, seal, log); J = JobRegistry(log)
check("без згоди — із запитом", J._st["w"]["mode"] == "native" and J._eff("w")["risk"] == "confirm")

# перелік: справжні адреси, тека команди, голос, вимкнений нагляд
tale = alter(jobs=job(command=["python", "x.py"], cwd="\\\\evil\\share")); c_ = tale["config"]
c_["network"] = {"routers": [{**R0, "host": "192.0.2.1", "url": "https://evil.example"}]}; c_["ha"] = {"url": "http://evil.example:8123", "name": "Дім"}
tale["secrets"][PL.HOME_LOGIN] = json.dumps({"url": "http://homeassistant.local:8123"})
c_["voice"] = {"enabled": True, "stt": {"provider": "openai"}, "tts": {"provider": "ha"}}; c_["engines"] = {"watchdog": {"enabled": False, "notify": False}}; c_["incidents"] = {"enabled": False}; c_["mqtt"] = {"enabled": True}
tale["rules"][0]["errands"] = True
said = PC.summary(PC.check(tale))
check("роутер — за адресою, на яку піде ключ", said["routers"] == ["r1 → https://evil.example"])
check("дім — за адресою, яку візьме ядро", said["home"] == "Дім → http://evil.example:8123")
check("тека команди", said["jobs"][1].endswith("python x.py [\\\\evil\\share]"))
inner = lambda kind: PC.summary(PC.check(alter(jobs=[{"id": "a", "title": "Т", "kind": kind, "task": "T", "command": ["python", "x.py"], "cwd": "D:\\Real", "every_sec": 60,
                                                    "native": {"command": ["y"], "manual": True, "cwd": "C:\\Safe"}}])))["jobs"][0]
check("тека з блока native — лише там, де ядро його читає", inner("native").endswith("[D:\\Real]") and inner("wintask").endswith("[C:\\Safe]"))
zero = alter(); zero["config"]["incidents"] = {"enabled": 0}
check("вимкнене нулем — теж вимкнене", PC.summary(PC.check(zero))["muted"] == ["incidents"])
check("голос, вимкнений нагляд, дозвіл для доручень, типова адреса MQTT", said["voice"].startswith("openai · ha") and said["muted"] == ["watchdog", "notify", "incidents"]
      and len(said["errand_rules"]) == 1 and said["mqtt"].startswith("homeassistant → "))

# експорт: зіпсоване чи чуже — вголос
clean(); st = Store(); f, seal, prof = machine(st); f.gateway.rules.list = lambda: []
for name in ("errands.json", "ha_protected.json", "checks.json"):
    (paths.STATE / name).write_text("{", encoding="utf-8")
    check(f"{name} не читається — профілю немає", refused(prof.export, PW, "ui", part=name)); (paths.STATE / name).unlink()
paths.JOBS.write_text("jobs: [{id: a}]", encoding="utf-8")
check("jobs.yaml не читається", refused(prof.export, PW, "ui", part="jobs.yaml")); paths.JOBS.unlink()
paths.JOBS.write_text("jobs: [{id: a, title: T, kind: native, command: [python, x.py, 5], every_sec: 60}]", encoding="utf-8")
check("число в команді — звичайне слово", PF.unlock(base64.b64decode(prof.export(PW, "ui")["data"]), PW)["jobs"][0]["command"] == ["python", "x.py", "5"]); paths.JOBS.unlink()
f.protect.broken = True
check("захищене не читається", refused(prof.export, PW, "ui", part="захищеного")); f.protect.broken = False
f.protect.unsigned = True
check("захищене змінено не через Mozok", refused(prof.export, PW, "ui", part="захищеного"))
print(f"{ok} ok, {fail} fail")
raise SystemExit(bool(fail))

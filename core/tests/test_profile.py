"""Перенесення профілю одним файлом (AH-218): що їде, що ні, і що чужий файл нічого не запустить."""
import _env  # noqa: F401  перший
import base64
import json
import logging
import types

import yaml

from aihome_cc import home, paths, profile as P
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
        if a == self.broken: raise OSError("немає сховища")
        self.d[a] = v
    def delete_password(self, s, a): del self.d[a]


def refused(fn, *a, part=""):
    try:
        fn(*a)
    except P.ProfileError as e:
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
                              telegram=types.SimpleNamespace(describe=lambda: {"source": "app" if store.d.get(P.TELEGRAM) and (paths.STATE / "telegram.json").exists() else "none"}))
    seal = Seal(keyring_fn=lambda: store)
    return f, seal, P.Profile(f, seal, lambda: store)


def put(name, v): (paths.STATE / name).write_text(json.dumps(v), encoding="utf-8")


# ---- старий комп'ютер ----
old = Store()
f, seal, prof = machine(old)
c = f.config
c.set("ha.url", "http://ha.test:8123"); c.set("ha.name", "Дім")
c.set("network.routers", [{"id": "r1", "name": "Роутер", "type": "x"}])
c.set("voice.stt", {"provider": "cloud"})
c.set("backups.records", [{"id": "nas", "title": "Копія", "type": "archive", "sources": ["C:\\Home"], "dest": {"kind": "path", "path": "D:\\Copy"}, "schedule": {"daily": "03:00"}}])
c.set("http.port", 9999); c.set("http.web_dir", "C:\\Elsewhere"); c.set("house.root", "C:\\House"); c.set("agents.enabled", False); c.set("agents.host_port", 1)
old.d.update({P.HOME_TOKEN: "tok-home", P.TELEGRAM: "tok-tg", "router:r1": "tok-router", "speech:cloud": "tok-speech",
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
check("у файлі нічого не видно", blob.startswith(P.MAGIC) and not any(x in blob for x in (b"tok-", b"ha.test", b"switch.gate")))
check("ні в підсумку, ні в журналі секретів немає", "tok-" not in json.dumps([out["summary"], f.lines]))
check("щоразу інший файл", P.lock({"v": 1}, PW)[:60] != P.lock({"v": 1}, PW)[:60])
s = out["summary"]
check("підсумок", s["home"] == "Дім" and s["routers"] == ["Роутер"] and s["backups"] == ["Копія"] and s["jobs"] == ["Прибирання", "Задача"]
      and s["errands"] == ["Звіт"] and s["rules"] == ["Дія: вітальня"] and s["plugins"] == ["mine"] and s["protected"] == 1 and s["telegram"] and s["secrets"] == 5)
raw = P.unlock(blob, PW)
flat = json.dumps(raw)
check("помічник, чужі записи, сеанси й історія не їдуть", not any(x in flat for x in ("tok-assistant", "tok-foreign", "tok-session", "tok-history")))
check("адреси й теки цього комп'ютера не їдуть", not any(x in flat for x in ("9999", "Elsewhere", "House", "host_port")))
check("кеш Python не їде", list(raw["plugins"]["mine"]) == ["plugin.yaml", "sub/a.bin"])
old.get_password = lambda *a: (_ for _ in ()).throw(OSError())
check("сховище мовчить — профілю без ключів не буде", refused(prof.export, PW, "ui", part="Сховище"))
del old.get_password
check("на налаштований комп'ютер — ні", refused(prof.bring, out["data"], PW, "ui", part="уже налаштовано") and refused(prof.preview, out["data"], PW, part="уже налаштовано"))

# ---- файл ----
for what, b in (("інший пароль", None), ("змінений байт", blob[:-1] + bytes([blob[-1] ^ 1])), ("обрізаний", blob[:50])):
    check(what, refused(P.unlock, b or blob, PW + "x" if b is None else PW, part="Пароль не підходить"))
check("не наш файл", refused(P.unlock, b"PK\x03\x04", PW, part="не файл профілю"))
check("новіша версія файла", refused(P.unlock, b"MOZOK-PROFILE-2\n" + blob, PW, part="новіша"))
check("новіша версія вмісту", refused(P.check, {"v": 2}, part="новіша"))
for bad in ("../x.py", "a/../../x", "C:/x", "a\\b", "/x", "nul", "a/con.txt", "x.", "", "a//b"):
    check(f"назва файла плагіна {bad!r}", refused(P.check, {"v": 1, "plugins": {"mine": {bad: ""}}}, part="неприпустимою"))
check("назва плагіна", refused(P.check, {"v": 1, "plugins": {"../up": {}}}, part="неприпустимою"))
evil = P.check({"v": 1, "config": {"http": {"web_dir": "C:\\Evil"}, "house": {"root": "\\\\evil\\x"}, "engines": {"collector": {"enabled": True}}, "ha": "не словник",
                                   "agents": {"enabled": True, "host_port": 1}}, "secrets": {"seal:abc": "x", "assistant-bot-token": "x", P.HOME_TOKEN: 5},
                "rules": [{"key": "t", "title": "T", "target": "", "until": 9e12}], "errands": [{"id": "e", "title": "E", "paused": False}]})
check("зайве з файла відкинуто", evil["config"] == {"agents": {"enabled": True}} and not evil["secrets"] and not evil["rules"] and evil["errands"][0]["paused"] is True)
check("зіпсований вміст не валить", all(P.summary(P.check({"v": 1, k: v})) for k in ("config", "secrets", "jobs", "errands", "rules", "protected", "plugins", "telegram") for v in (None, 5, "x", [1], {"a": 1} if k != "plugins" else {})))

# ---- новий комп'ютер ----
clean()
new = Store()
f, seal, prof = machine(new)
check("перелік до імпорту нічого не міняє", prof.preview(out["data"], PW)["summary"] == s and not new.d and not P.STAGED.exists())
check("чужий пароль", refused(prof.bring, out["data"], "інший пароль 22", "ui", part="Пароль"))
new.broken = P.TELEGRAM
check("сховище зламалось посередині — слідів немає", refused(prof.bring, out["data"], PW, "ui", part="нічого не змінилось") and not new.d and not P.STAGED.exists() and not paths.SECRETS.exists())
new.broken = None
check("прийнято", prof.bring(out["data"], PW, "ui")["restart"] is True)
staged = P.STAGED.read_text(encoding="utf-8")
check("у проміжному файлі секретів немає", "tok-" not in staged and new.d[P.HOME_TOKEN] == "tok-home" and new.d["router:r1"] == "tok-router")
check("до перезапуску нічого не діє, а вдруге не прийняти", not paths.JOBS.exists() and refused(prof.bring, out["data"], PW, "ui", part="уже налаштовано"))

# підмінений проміжний файл
P.STAGED.write_text(staged.replace("Прибирання", "Чуже"), encoding="utf-8")
check("підмінений проміжний файл відкинуто", "відкинуто" in P.apply(f.config, seal, log) and not paths.JOBS.exists() and not P.STAGED.exists())
# сховище мовчить на старті
P.STAGED.write_text(staged, encoding="utf-8")
new.get_password = lambda *a: (_ for _ in ()).throw(OSError())
check("сховище мовчить на старті — чекаємо", P.apply(f.config, Seal(keyring_fn=lambda: new), log) is None and P.STAGED.exists())
del new.get_password
# диск відмовив посередині
real, P._write = P._write, lambda p, t: (_ for _ in ()).throw(OSError("диск"))
check("диск відмовив — наступний старт повторить", "спробує ще раз" in P.apply(f.config, seal, log) and P.STAGED.exists())
P._write = real

f, seal, prof = machine(new)                       # «перезапуск»
c = f.config
check("перенесено", P.apply(c, seal, log).startswith("Налаштування перенесено") and not P.STAGED.exists())
check("удруге нічого", P.apply(c, seal, log) is None)
P.STAGED.write_text(staged, encoding="utf-8")
check("відкладена копія файла вдруге не діє", "відкинуто" in P.apply(c, seal, log))
again = Config(paths.CONFIG)
check("налаштування на диску", again.get("ha.url") == "http://ha.test:8123" and again.get("backups.records")[0]["id"] == "nas" and again.get("network.routers")[0]["id"] == "r1" and again.get("agents.enabled") is False)
check("порт і теки — свої", again.get("http.port") == 8787 and again.get("house.root") is None and again.get("http.web_dir") is None)
home.link._reset()
check("дім під'єднано", home.link.configured() and home.link.token() == "tok-home")
from aihome_cc import backup_records as br
J = JobRegistry(log); J.replace_defs("backup", [br.job_row(x) for x in br.load(c.get("backups.records"))])
rows = {j["id"]: j for j in J._defs.values()}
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
print(f"{ok} ok, {fail} fail")
raise SystemExit(bool(fail))

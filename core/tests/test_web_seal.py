"""Печатка сеансів пристроїв і налаштувань доступу (AH-287): змінене не через Mozok не діє."""
import sys, pathlib, tempfile, json
import _env  # noqa: F401 — ізольована тека даних
from _web_core import GW, H, fake, log, now
from aihome_cc import web_access as wa
from aihome_cc.web_access import WebAccess, WebAccessError
from aihome_cc.adapters import http_api
from starlette.testclient import TestClient

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
w = WebAccess(log, tmp / "s.json", tmp / "ss.json", clock=lambda: now[0]); w.configure(enabled=True); f = fake(w)

# ---- AH-287: печатка сеансів пристроїв і налаштувань доступу ----
from aihome_cc import seal as sl
class Ring:
    def __init__(self): self.d = {}; self.down = False
    def get_password(self, s, u):
        if self.down: raise RuntimeError("no keyring")
        return self.d.get((s, u))
    def set_password(self, s, u, v):
        if self.down: raise RuntimeError("no keyring")
        self.d[(s, u)] = v
sd = pathlib.Path(tempfile.mkdtemp()); sf, ssf = sd / "s.json", sd / "ss.json"
ring = Ring()
def sw(r=ring): return WebAccess(log, sf, ssf, clock=lambda: now[0], seal=sl.Seal(None, lambda: r, "T", home="h"))
def pair_one(x, level="full", name="Телефон"):
    return x.pair(x.new_code(level)["code"], name, "192.168.1.9")[0]
# файли з версії без печатки: приймаються один раз
plain = WebAccess(log, sf, ssf, clock=lambda: now[0]); plain.configure(enabled=True); old_tok = pair_one(plain)
before = ssf.read_text(encoding="utf-8")
s1 = sw()
check("seal: sessions and settings from a version without the seal are kept and sealed once", s1.enabled and s1.auth(old_tok) is not None and s1.changed == []
      and sorted(a for a, _, _ in s1.notes) == ["web.seal", "web.seal"] and sw().notes == [])
check("seal: the files look as they did, an older core still reads them", isinstance(json.loads(ssf.read_text(encoding="utf-8")), list) and set(json.loads(sf.read_text(encoding="utf-8"))) == {"enabled", "port", "default_level"})
tok2 = pair_one(s1, "act", "Планшет")
check("seal: pairing and a level change leave a file the next start accepts", sw().auth(tok2)["level"] == "act" and (s1.set_level(s1.describe()["sessions"][0]["id"], "view"), sw().changed)[1] == [])
tok_gone = pair_one(s1, "view", "Зайвий"); s1.revoke(next(x["id"] for x in s1.describe()["sessions"] if x["name"] == "Зайвий"))
check("seal: so does a revoke", sw().changed == [] and sw().auth(tok_gone) is None and sw().auth(tok2) is not None)
now[0] += 400; s1.auth(old_tok, "192.168.1.77")
check("seal: 'last seen' and the address are outside the seal", sw().changed == [] and ring.d and json.loads(ssf.read_text(encoding="utf-8"))[0]["ip"] in ("192.168.1.77", "192.168.1.9"))
# дописаний сеанс: програма на цьому комп'ютері хоче повний контроль через мережевий порт
good = ssf.read_text(encoding="utf-8")
rows = json.loads(good); mine = "attacker-key"
rows.append({"id": "evil01", "hash": wa._hash(mine), "name": "x", "created": now[0], "seen": now[0], "ip": "127.0.0.1", "level": "full", "can_act": True})
ssf.write_text(json.dumps(rows), encoding="utf-8")
bad = sw()
check("seal: a session written into the file by hand opens nothing, and neither do the others", bad.auth(mine) is None and bad.auth(old_tok) is None and bad.auth(tok2) is None
      and bad.changed == ["sessions"] and bad.describe()["changed"] == ["sessions"] and bad.describe()["sessions"] == [])
check("seal: the owner is told in the journal", [a for a, k, _ in bad.notes if not k] == ["web.unsigned"] and "заново" in bad.notes[0][2])
check("seal: it stays so across restarts until the owner pairs a device", sw().changed == ["sessions"])
rows[0]["level"], rows[0]["can_act"] = "full", True; ssf.write_text(json.dumps(rows[:-1]), encoding="utf-8")
check("seal: raising a level in the file is a change too", sw().changed == ["sessions"] and sw().auth(old_tok) is None)
ssf.write_text(before, encoding="utf-8")
check("seal: an older copy of the file (a backup) is a change", sw().changed == ["sessions"])
ssf.write_text("{not json", encoding="utf-8")
check("seal: an unreadable file is a change, not an empty list", sw().changed == ["sessions"])
ssf.unlink()
check("seal: a deleted file is a change", sw().changed == ["sessions"])
ssf.write_text(good, encoding="utf-8")
check("seal: the very file Mozok wrote last is accepted again", sw().changed == [] and sw().auth(tok2) is not None)
ssf.write_text(json.dumps(rows), encoding="utf-8"); back = sw(); tok3 = pair_one(back, "view", "Новий")
check("seal: pairing a device anew clears the mark and only that device is in", back.changed == [] and [x["name"] for x in back.describe()["sessions"]] == ["Новий"]
      and sw().changed == [] and sw().auth(tok3) is not None and sw().auth(mine) is None)
# налаштування: «увімкнено», дописане у файл
off = sw(); off.configure(enabled=False)
sf.write_text(json.dumps({"enabled": True, "port": 8788, "default_level": "full"}), encoding="utf-8")
flip = sw()
check("seal: access switched on in the file by hand stays off", not flip.enabled and flip.changed == ["settings"] and flip.auth(tok3) is None and [a for a, k, _ in flip.notes if not k] == ["web.unsigned"])
flip.configure(enabled=True)
check("seal: the owner switching it on in the window settles it", flip.changed == [] and sw().enabled and sw().changed == [])
# сховище паролів
ring.down = True
dn = sw()
check("seal: with the password store down from the start the files are read as before", dn.enabled and dn.changed == [] and dn.auth(tok3) is not None)
ring.down = False; live = sw(); n_before = len(live.describe()["sessions"]); ring.down = True
try: live.pair(live._code["code"] if live._code else "000000", "x", "192.168.1.9"); refused = False
except WebAccessError: refused = True
ring.down = False; code = live.new_code("view")["code"]; ring.down = True
try: live.pair(code, "Ще один", "192.168.1.9"); took = True
except WebAccessError as e: took = False; said = str(e)
check("seal: the store vanishing mid-run refuses the change and nothing half-written is left", refused and not took and "Сховище" in said and len(live.describe()["sessions"]) == n_before)
ring.down = False
check("seal: and the next start still accepts the file", sw().changed == [] and len(sw().describe()["sessions"]) == n_before)
keep = ssf.read_text(encoding="utf-8"); ro = sw(); sid9 = ro.describe()["sessions"][0]["id"]
real_save = wa._save
def no_disk(path, data):
    if path == ssf: raise OSError("disk")
    real_save(path, data)
wa._save = no_disk
try: ro.revoke(sid9); held = False
except OSError: held = True
wa._save = real_save
check("seal: a write that failed after the store took the new seal leaves a file the next start accepts", held and len(ro.describe()["sessions"]) == n_before
      and ssf.read_text(encoding="utf-8") == keep and sw().changed == [])
r2 = Ring(); fresh_dir = pathlib.Path(tempfile.mkdtemp()); f1, f2 = fresh_dir / "s.json", fresh_dir / "ss.json"
def nw(): return WebAccess(log, f1, f2, clock=lambda: now[0], seal=sl.Seal(None, lambda: r2, "T", home="h2"))
n0 = nw()
check("seal: a new install has nothing to complain about and creates no files", n0.changed == [] and n0.notes == [] and not n0.enabled and not f1.exists() and not f2.exists())
# рецензія: файл, якого ніколи не було, не можна підкласти «як зі старої версії»
f1.write_text(json.dumps({"enabled": True, "port": 8788, "default_level": "full"}), encoding="utf-8")
f2.write_text(json.dumps([{"id": "evil02", "hash": wa._hash(mine), "name": "x", "created": 1, "seen": now[0], "ip": "127.0.0.1", "level": "full", "can_act": True}]), encoding="utf-8")
planted = nw()
check("seal: files planted where none existed (access never switched on) open nothing", not planted.enabled and planted.auth(mine) is None and sorted(planted.changed) == ["sessions", "settings"]
      and not any(k for _, k, _ in planted.notes))
f1.unlink(); f2.unlink(); on = nw(); on.configure(enabled=True)
f2.write_text(json.dumps([{"id": "evil03", "hash": wa._hash(mine), "name": "x", "created": 1, "seen": now[0], "ip": "127.0.0.1", "level": "full", "can_act": True}]), encoding="utf-8")
check("seal: access on but no device ever paired: a planted sessions file opens nothing", nw().enabled and nw().auth(mine) is None and nw().changed == ["sessions"])
# власник прочитав і лишає, як є: позначка зникає без під'єднання пристрою
seen = nw(); seen.accept("sessions")
check("seal: the owner can dismiss the mark, and the planted session stays out", seen.changed == [] and nw().changed == [] and nw().auth(mine) is None and nw().describe()["sessions"] == [])
one = pair_one(seen, "view")
f1.write_text(json.dumps({"enabled": True, "port": 9999, "default_level": "full"}), encoding="utf-8")
tam = nw()
check("seal: changed settings give neither the port nor the proposed level", tam.changed == ["settings"] and tam.port == 8788 and tam.describe()["default_level"] == "view" and not tam.enabled)
tam.accept("settings")
check("seal: dismissing the settings mark leaves access off and the paired device known", nw().changed == [] and not nw().enabled and nw().port == 8788 and len(nw().describe()["sessions"]) == 1)
# рецензія: давно не бачений пристрій прибрано лише з пам'яті, далі запис не вдався — живий пристрій не має втратити доступ
live2 = nw(); live2.configure(enabled=True); t_old = pair_one(live2, "view", "Давній"); t_new = pair_one(live2, "view", "Живий")
now[0] += 89 * 86400; live2.auth(t_new, "192.168.1.9"); now[0] += 2 * 86400
on_disk = {x["name"] for x in json.loads(f2.read_text(encoding="utf-8"))}
live2 = nw(); live2.describe()                              # давнього прибрано з пам'яті, на диску він іще лежить
wa._save = lambda path, data: (_ for _ in ()).throw(OSError("disk")) if path == f2 else real_save(path, data)
now[0] += 400; got = live2.auth(t_new, "192.168.1.9")
wa._save = real_save
check("seal: an idle prune followed by a failed write does not lock the live device out", "Давній" in on_disk and got is not None and nw().changed == [] and nw().auth(t_new) is not None and nw().auth(t_old) is None)
# рецензія (другий прохід): «востаннє бачили», підправлене у файлі, не повертає давно не бачений сеанс
rows = json.loads(f2.read_text(encoding="utf-8"))
for x_ in rows:
    if x_["name"] == "Давній": x_["seen"] = now[0]
keep_ss = f2.read_text(encoding="utf-8"); f2.write_text(json.dumps(rows), encoding="utf-8")
check("seal: a «last seen» edited in the file is a change: the stale session does not come back", nw().changed == ["sessions"] and nw().auth(t_old) is None)
f2.write_text(keep_ss, encoding="utf-8"); check("…and the untouched file is still fine", nw().changed == [] and nw().auth(t_new) is not None)
# файл, запечатаний першою збіркою з печаткою (без доби), приймається один раз і перепечатується
r10 = Ring(); d10 = pathlib.Path(tempfile.mkdtemp()); k1, k2 = d10 / "s.json", d10 / "ss.json"
def w10(): return WebAccess(log, k1, k2, clock=lambda: now[0], seal=sl.Seal(None, lambda: r10, "T", home="h10"))
e10 = w10(); e10.configure(enabled=True); t10 = pair_one(e10, "full")
sl.Seal(None, lambda: r10, "T", home="h10").stamp(wa.SEAL_SESSIONS, wa._sessions_payload(json.loads(k2.read_text(encoding="utf-8")), legacy=True))
up = w10()
check("seal: a sessions file sealed in the earlier shape keeps its devices", up.changed == [] and up.auth(t10) is not None and w10().changed == [])
rows10 = json.loads(k2.read_text(encoding="utf-8")); rows10[0]["seen"] = now[0] - 5 * 86400; k2.write_text(json.dumps(rows10), encoding="utf-8")
check("…and after that the earlier shape no longer passes", w10().changed == ["sessions"])
# рецензія (другий прохід): файл із версії без печатки з рядком проміжної версії, і перший запис не вдався — пристрої лишаються
r9 = Ring(); d9 = pathlib.Path(tempfile.mkdtemp()); h1, h2 = d9 / "s.json", d9 / "ss.json"
h1.write_text(json.dumps({"enabled": True, "port": 8788}), encoding="utf-8")
h2.write_text(json.dumps([{"id": "old001", "hash": wa._hash(mine), "name": "Планшет", "created": 1, "seen": now[0], "ip": "192.168.1.7", "level": "act", "can_act": True}]), encoding="utf-8")
def w9(): return WebAccess(log, h1, h2, clock=lambda: now[0], seal=sl.Seal(None, lambda: r9, "T", home="h9"))
wa._save = lambda path, data: (_ for _ in ()).throw(OSError("disk")) if path == h2 else real_save(path, data)
first = w9(); first_ok = first.auth(mine) is not None
wa._save = real_save
check("seal: adopting an older file whose tidy-up write failed still leaves it accepted next time", first_ok and w9().changed == [] and w9().auth(mine)["level"] == "act")
# рецензія: перший у житті запис не вдався — це не «змінено не через Mozok»
r5 = Ring(); d5 = pathlib.Path(tempfile.mkdtemp()); g1, g2 = d5 / "s.json", d5 / "ss.json"
def w5(): return WebAccess(log, g1, g2, clock=lambda: now[0], seal=sl.Seal(None, lambda: r5, "T", home="h5"))
x5 = w5(); x5.configure(enabled=True); code5 = x5.new_code("view")["code"]
wa._save = lambda path, data: (_ for _ in ()).throw(OSError("disk")) if path == g2 else real_save(path, data)
try: x5.pair(code5, "П", "192.168.1.9"); first_failed = False
except OSError: first_failed = True
wa._save = real_save
check("seal: a failed first-ever write is not a change, and the code still works", first_failed and w5().changed == [] and x5.pair(code5, "П", "192.168.1.9")[1]["level"] == "view" and w5().changed == [])
# мережевий застосунок: невдалий запис — зрозуміла відповідь, а не збій
f.web = x5; app5 = http_api.build_app(f, "SHELLTOKEN" * 4, lan=True); c5 = TestClient(app5, base_url="http://192.168.1.2:8790", client=("192.168.1.50", 5555))
code6 = x5.new_code("view")["code"]
wa._save = lambda path, data: (_ for _ in ()).throw(OSError("disk")) if path == g2 else real_save(path, data)
resp = c5.post("/api/v1/web/pair", json={"code": code6, "name": "Т"})
wa._save = real_save
check("a failed write while pairing is a plain 503, and the same code pairs afterwards", resp.status_code == 503 and "error" in resp.json() and c5.post("/api/v1/web/pair", json={"code": code6, "name": "Т"}).status_code == 200)
# вікно: «переглянуто» для файлів, змінених не через Mozok, і зрозуміла відповідь, коли запис не вдався
f2.write_text(json.dumps([{"id": "evil04", "hash": wa._hash(mine), "name": "x", "created": 1, "seen": now[0], "ip": "127.0.0.1", "level": "full", "can_act": True}]), encoding="utf-8")
f.web = la7_web = nw(); la7 = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4), base_url="http://127.0.0.1:8787")
check("window: the mark is visible in the answer", la7.get("/api/v1/web", headers=H).json()["changed"] == ["sessions"])
wa._save = lambda path, data: (_ for _ in ()).throw(OSError("disk")) if path == f2 else real_save(path, data)
r503 = la7.post("/api/v1/web", json={"accept": "sessions"}, headers=H)
wa._save = real_save
check("window: accepting with a failed write is a 503 and the mark stays", r503.status_code == 503 and la7.get("/api/v1/web", headers=H).json()["changed"] == ["sessions"])
racc = la7.post("/api/v1/web", json={"accept": "sessions"}, headers=H)
check("window: accepting clears the mark, lets nobody in and needs the owner", racc.status_code == 200 and racc.json()["changed"] == [] and nw().auth(mine) is None
      and la7.post("/api/v1/web", json={"accept": "sessions"}).status_code == 401 and la7.post("/api/v1/web", json={"accept": "x"}, headers=H).status_code == 400)
class GW2(GW):
    fail = True; seen = []
    def accept_rules(self, by):
        if self.fail: raise OSError("disk")
        self.seen.append(by)
    def revoke(self, key, by): raise OSError("disk")
    def rule_errands(self, key, on, by): raise OSError("disk")
f.gateway = GW2()
check("window: a permissions change that could not be written is a 503, not a crash",
      [la7.post("/api/v1/approvals/rules", json=b, headers=H).status_code for b in ({"accept": True}, {"revoke": "k"}, {"key": "k", "errands": True})] == [503, 503, 503])
GW2.fail = False
x5.configure(enabled=True); f.web = x5; lan8 = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, lan=True), base_url="http://192.168.1.2:8790", client=("192.168.1.51", 5555))
paired8 = lan8.post("/api/v1/web/pair", json={"code": x5.new_code("full")["code"], "name": "Повний"})
far = lan8.post("/api/v1/approvals/rules", json={"accept": True})
check("only the window clears the permissions mark: a paired device with the full level is refused", paired8.status_code == 200 and far.status_code == 403 and far.json().get("code") == "local_only" and GW2.seen == []
      and lan8.post("/api/v1/web", json={"accept": "sessions"}).status_code == 403)
f.web = la7_web
check("window: accepting the permissions file reaches the gateway", la7.post("/api/v1/approvals/rules", json={"accept": True}, headers=H).status_code == 200 and len(GW2.seen) == 1)
f.gateway = GW(); f.web = w

print(f"{ok} ok, {fail} fail")

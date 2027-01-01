"""Тести бекапів (AH-158): розбір журналів, знімки restic (заступник), відновлення в окрему теку."""
import os, sys, json, logging, pathlib, tempfile, time, types, datetime
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import backups as b

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
NOW = datetime.datetime(2026, 12, 25, 22, 0, 0).timestamp()
def target(name, text, **kw):
    p = tmp / f"{name}.log"
    if text is not None: p.write_text(text, encoding="utf-8")
    return dict({"id": name, "title": name, "job": "j_" + name, "where": "w", "keeps": "k", "log": p, "ok": "restic OK", "start": "=== старт"}, **kw)

GOOD = """2026-12-24 04:00:02  === старт ===
2026-12-24 04:00:27  restic OK, знімок 8ec78498, код 0
2026-12-24 04:00:28  === завершено ===
2026-12-25 04:00:02  === старт ===
2026-12-25 04:00:15  нових даних: 0.02 ГБ
2026-12-25 04:00:25  файлів 32530, 7.30 ГБ; на NAS додано 0.01 ГБ; 11 с
2026-12-25 04:00:25  restic OK, знімок 6f97d0b2, код 0
2026-12-25 04:00:26  === завершено ===
"""
r = b.read_target(target("good", GOOD), NOW)
check("fresh → ok", r["state"] == "ok" and r["age_h"] == 18.0 and r["last_ok"] == datetime.datetime(2026, 12, 25, 4, 0, 25).timestamp())
check("detail from the last run", "7.30 ГБ" in r["detail"] and "6f97d0b2" in r["detail"] and "8ec78498" not in r["detail"])
check("lines: last run only, short time", r["lines"][0] == "04:00  === старт ===" and len(r["lines"]) == 5)
check("27 h → warn", b.read_target(target("good", GOOD), NOW + 9 * 3600)["state"] == "warn")
check("51 h → crit", b.read_target(target("good", GOOD), NOW + 33 * 3600)["state"] == "crit")
FAILED = GOOD + "2026-12-25 21:00:02  === старт ===\n2026-12-25 21:00:09  ПОМИЛКА: сховище недоступне\n"
r = b.read_target(target("failed", FAILED), NOW)
check("failed later run → warn with its last line", r["state"] == "warn" and r["detail"] == "ПОМИЛКА: сховище недоступне" and r["last_ok"] is not None)
r = b.read_target(target("never", "2026-12-25 04:00:02  === старт ===\n2026-12-25 04:00:03  ПОМИЛКА\n"), NOW)
check("never succeeded → crit", r["state"] == "crit" and r["last_ok"] is None)
r = b.read_target(target("missing", None), NOW)
check("no log → unknown, not an alarm", r["state"] == "unknown" and "недоступний" in r["detail"])
check("garbage log → crit, no crash", b.read_target(target("junk", "\x00\x01 not a log\n\n"), NOW)["state"] == "crit")
check("restorable flag", b.read_target(target("r", GOOD, restic={}), NOW)["restorable"] is True and not b.read_target(target("good", GOOD), NOW)["restorable"])

# ---- реєстр: розклад із завдань ----
journal = []
facade = types.SimpleNamespace(
    jobs=types.SimpleNamespace(list=lambda: [{"id": "j_good", "schedule": "щодня 04:00", "paused": False, "running": True, "next": 123.0, "can_run": True}]),
    journal=types.SimpleNamespace(add=lambda *a, **k: journal.append(a)))
calls = []
SNAPS = [{"short_id": "aaaa1111", "time": "2026-12-24T04:00:10.123456789+02:00", "paths": ["C:\\AIHome"],
          "summary": {"total_files_processed": 10, "total_bytes_processed": 2 * 2**30, "data_added_packed": 5}},
         {"short_id": "bbbb2222", "time": "2026-12-25T04:00:10.5+02:00", "paths": ["C:\\AIHome"]},
         {"short_id": "bad", "time": "nonsense"}]
mode = {"code": 0, "write": True}
def runner(cfg, args, timeout):
    calls.append(args)
    if args[0] == "snapshots":
        return mode["code"], json.dumps(SNAPS), "Fatal: wrong password or no key found"
    if args[0] == "restore":
        tgt = pathlib.Path(args[args.index("--target") + 1])
        if mode["write"]:
            (tgt / "docs").mkdir(parents=True); (tgt / "docs" / "a.md").write_text("x")
        return mode["code"], "Summary: Restored 1 files/dirs (1 B) in 0:00", "Fatal: boom"
root = tmp / "restore"
bk = b.Backups(facade, logging.getLogger("t"), [target("good", GOOD, restic={"repo": tmp, "password_file": tmp / "p"}), target("missing", None)],
               restore_root=root, runner=runner, now=lambda: NOW)
bk.source = pathlib.PureWindowsPath(r"C:\AIHome")
d = bk.describe()
check("describe merges schedule", d["targets"][0]["schedule"] == "щодня 04:00" and d["targets"][0]["running"] is True and d["targets"][0]["next"] == 123.0)
check("target without a job row", d["targets"][1]["schedule"] == "" and d["targets"][1]["can_run"] is False)
check("describe has no paths to secrets", "password" not in json.dumps(d))

s = bk.snapshots()
check("snapshots parsed, newest first, bad skipped", [x["id"] for x in s] == ["bbbb2222", "aaaa1111"] and s[1]["bytes"] == 2 * 2**30 and s[0]["bytes"] is None)
check("snapshot time", abs(s[1]["time"] - datetime.datetime(2026, 12, 24, 4, 0, 10, tzinfo=datetime.timezone(datetime.timedelta(hours=2))).timestamp()) < 1)
n = len(calls); bk.snapshots()
check("snapshots cached", len(calls) == n)
check("read-only flags", calls[0] == ["snapshots", "--json", "--no-lock"])
def refused(fn, *a, part=""):
    try: fn(*a)
    except b.BackupError as e: return part in str(e)
    return False
mode["code"] = 1
check("repo error → last stderr line, old list kept", refused(bk.snapshots, True, part="wrong password") and bk.snapshots()[0]["id"] == "bbbb2222")
mode["code"] = 0

# шлях усередині AIHome
check("path ok", bk._rel(f" repo{os.sep}scripts/ ") == "repo/scripts" and bk._rel("") == "")
check("include refuses escapes", all(refused(bk._rel, p) for p in ("../x", "a/../b", "C:/Windows" if os.name == "nt" else "a/..", "a//b", "a/./b", "x" * 400, "a|b" if os.name == "nt" else "a\0b")))

check("unknown snapshot", refused(bk.start_restore, "zzzz", "", part="немає"))
r = bk.start_restore("aaaa1111", "docs", "ui")
for _ in range(100):
    if bk.restore["state"] != "running": break
    time.sleep(0.02)
rs = bk.restore
tgt = pathlib.Path(rs["target"])
check("restore done into a new folder under the restore root", rs["state"] == "done" and rs["ok"] and tgt.parent == root and tgt.name.endswith("_aaaa1111") and (tgt / "AIHome" / "docs" / "a.md").is_file())
ra = calls[-1]
check("restore args: snapshot, target, include, never AIHome itself", ra[:2] == ["restore", "aaaa1111:/C/AIHome"] and ra[ra.index("--include") + 1] == "/docs"
      and not str(tgt).lower().startswith(r"c:\aihome" + "\\"))
next((t.join(10) for t in __import__("threading").enumerate() if t.name == "restore"), None)
check("restore journaled twice", sum(x[1] == "backups.restore" for x in journal) == 2)
check("describe shows restore", bk.describe()["restore"]["state"] == "done")

mode["write"] = False
bk._now = lambda: NOW + 1
bk.start_restore("aaaa1111", "nope")
for _ in range(100):
    if bk.restore["state"] != "running": break
    time.sleep(0.02)
check("nothing restored → failed, empty folder removed", bk.restore["state"] == "failed" and "немає такого шляху" in bk.restore["result"] and not pathlib.Path(bk.restore["target"]).exists())
mode.update(code=1, write=True); bk._now = lambda: NOW + 2
bk.start_restore("bbbb2222", "docs")
for _ in range(100):
    if bk.restore["state"] != "running": break
    time.sleep(0.02)
check("restic error → failed with its text, partial data kept", bk.restore["state"] == "failed" and "boom" in bk.restore["result"] and pathlib.Path(bk.restore["target"]).exists())
mode["code"] = 0

# повний знімок: перевірка місця
SNAPS[0]["summary"]["total_bytes_processed"] = 10**15
bk._snaps = {}
check("full restore refused when the disk is too small", refused(bk.start_restore, "aaaa1111", "", part="Мало місця"))

# одночасно — одне
import threading
gate = threading.Event()
def slow(cfg, args, timeout):
    if args[0] == "restore": gate.wait(2); return 0, "ok", ""
    return runner(cfg, args, timeout)
bk._run = slow; bk._now = lambda: NOW + 3
bk.start_restore("bbbb2222", "docs")
check("second restore refused while one runs", refused(bk.start_restore, "bbbb2222", "docs", part="вже виконується"))
gate.set()
next((t.join(10) for t in threading.enumerate() if t.name == "restore"), None)      # його рядок журналу не має з'явитись посеред наступних перевірок

# ---- архіви на Home Assistant (AH-171): лише перелік ----
from aihome_cc.actions import ActionRegistry, Journal
listed = []
LIST = "/share/aihome-backup/aihome-20261224.tar.gz|1938398326|1798076122\n/share/aihome-backup/aihome-20261225.tar.gz|1941309177|1798162534\nсміття\n/x/y|abc|1\n"
def lister(cfg):
    listed.append(cfg)
    if mode.get("ssh_down"): raise b.BackupError("Home Assistant не відповів по SSH: перелік архівів недоступний.")
    return LIST
reg = ActionRegistry(Journal(tmp / "journal.jsonl"), logging.getLogger("t"))
f2 = types.SimpleNamespace(jobs=facade.jobs, journal=facade.journal, actions=reg)
cf = tmp / "restic_check.json"
ha_t = target("ha", GOOD, archives={"host": "h", "dir": "/share/aihome-backup", "pattern": "aihome-*.tar.gz"})
checks = {"code": 0, "out": "check snapshots, trees and blobs\nno errors were found\n", "err": "", "gate": None}
def runner2(cfg, args, timeout):
    calls.append(args)
    if args[0] == "check":
        if checks["gate"]: checks["gate"].wait(2)
        if checks.get("boom"): raise OSError("disk gone")
        return checks["code"], checks["out"], checks["err"]
    return runner(cfg, args, timeout)
bk2 = b.Backups(f2, logging.getLogger("t"), [ha_t, target("r", GOOD, restic={"repo": tmp, "password_file": tmp / "p"})], restore_root=root,
                runner=runner2, now=lambda: NOW, lister=lister, check_file=cf)
ar = bk2.archives()
check("archives: parsed, newest first, junk skipped", [x["name"] for x in ar] == ["aihome-20261225.tar.gz", "aihome-20261224.tar.gz"] and ar[0]["bytes"] == 1941309177 and ar[0]["time"] == 1798162534)
bk2.archives(); check("archives cached; refresh asks again", len(listed) == 1 and bk2.archives(True) and len(listed) == 2)
mode["ssh_down"] = True
check("archives: SSH down → refusal, cached list kept", refused(bk2.archives, True, part="SSH") and len(bk2.archives()) == 2)
mode.pop("ssh_down")
check("archives: target without them", refused(bk.archives, part="не налаштовано"))
d2 = bk2.describe()
check("describe: flags and no check yet", d2["targets"][0]["has_archives"] and not d2["targets"][0]["checkable"] and d2["targets"][1]["checkable"] and not d2["targets"][1]["has_archives"] and d2["check"] is None)

# ---- restic check (AH-171): дія рівня confirm, підсумок у файлі стану ----
def wait_check(bkx):
    for _ in range(200):
        st = bkx.check_state()
        if st and st["state"] != "running":
            with bkx._lock: return st              # підсумок уже на диску, а потік ще відпускає свою позначку
        time.sleep(0.01)
    raise AssertionError("перевірка не завершилась")
act = next(a for a in reg.list() if a["id"] == b.CHECK_ACTION)
check("check: registered as a confirm action; not for a setup without restic", act["risk"] == "confirm" and act["target"] == "Restic на NAS"
      and b.CHECK_ACTION not in [a["id"] for a in (lambda r_: (b.Backups(types.SimpleNamespace(jobs=facade.jobs, journal=facade.journal, actions=r_), logging.getLogger("t"), [ha_t], check_file=cf), r_.list())[1])(ActionRegistry(Journal(tmp / "j2.jsonl"), logging.getLogger("t")))])
try: reg.run(b.CHECK_ACTION, "ui"); unconfirmed = False
except PermissionError: unconfirmed = True
check("check: does not run unconfirmed", unconfirmed and not cf.exists())
checks["gate"] = threading.Event()
rec = reg.run(b.CHECK_ACTION, "ui", confirmed=True)
check("check: action returns at once, state is running", rec["ok"] and bk2.check_state()["state"] == "running" and bk2.describe()["check"]["state"] == "running")
check("check: second start refused while running", refused(bk2.start_check, "ui", part="вже виконується") and reg.run(b.CHECK_ACTION, "ui", confirmed=True)["ok"] is False)
checks["gate"].set(); st = wait_check(bk2); checks["gate"] = None
check("check ok: no errors, plain `check`, journaled, persisted", st["ok"] and st["result"] == "Помилок не знайдено." and calls[-1] == ["check"] and journal[-1][1] == b.CHECK_ACTION
      and json.loads(cf.read_text(encoding="utf-8"))["state"] == "done" and st["finished"] == NOW)
checks.update(code=1, err="Fatal: unable to create lock in backend: repository is already locked by PID 123")
bk2.start_check("ui"); st = wait_check(bk2)
check("check: repository busy → says so, not «errors found»", st["ok"] is False and "зайняте" in st["result"])
checks.update(code=1, err="error for tree 1a2b: missing blob\nFatal: repository contains errors")
bk2.start_check("ui"); st = wait_check(bk2)
check("check: errors → failed with restic's last line", st["state"] == "failed" and "repository contains errors" in st["result"])
checks["boom"] = True
bk2.start_check("ui"); st = wait_check(bk2); checks.pop("boom")
check("check: cannot run → failed, not stuck running", st["state"] == "failed" and "disk gone" in st["result"] and not bk2._checking)
checks.update(code=0, err="")
st = bk2.run_check("розклад")
check("check from the schedule: same file, actor recorded", st["ok"] and st["by"] == "розклад" and json.loads(cf.read_text(encoding="utf-8"))["by"] == "розклад" and journal[-1][0] == "розклад")
cf.write_text(json.dumps({"state": "running", "started": NOW - b.CHECK_TIMEOUT - 400, "ok": None, "result": "", "by": "розклад"}), encoding="utf-8")
check("check: a run that vanished is shown as interrupted, and a new one may start", bk2.check_state()["state"] == "unknown" and bk2.check_state()["ok"] is None and "перервано" in bk2.check_state()["result"])
cf.write_text(json.dumps({"state": "running", "started": NOW - 60, "ok": None, "result": "", "by": "розклад"}), encoding="utf-8")
check("check: another process is checking → refused", refused(bk2.start_check, "ui", part="вже виконується") and refused(bk2.run_check, "розклад", part="вже виконується"))
GONE = {"pid": 999_999_996, "born": 1}
cf.write_text(json.dumps({"state": "running", "started": NOW - 60, "ok": None, "result": "", "by": "розклад", "owner": b.os_child.mark(os.getppid())}), encoding="utf-8")
check("check: its process is alive → still running, and its marks do not leave the core", bk2.check_state()["state"] == "running" and "owner" not in bk2.check_state())
cf.write_text(json.dumps({"state": "running", "started": NOW - 60, "ok": None, "result": "", "by": "розклад", "owner": GONE}), encoding="utf-8")
check("check: its process is gone → the outcome is unknown at once, not after two hours", bk2.check_state()["state"] == "unknown")
cf.with_name("restore_running.json").write_text(json.dumps({"state": "running", "snapshot": "aaaa1111", "path": "docs", "target": "X", "started": NOW, "owner": GONE}), encoding="utf-8")
n = len(journal)
def again(): return b.Backups(bk2.facade, bk2.log, targets=bk2._fixed, restore_root=root, runner=bk2._run, now=lambda: NOW, check_file=cf)
made_ = again
def again(): x = made_(); x.recover(); return x
check("a helper process does not take the marks away from the core", made_().restore is None and cf.with_name("restore_running.json").exists())
bk5 = again(); new = journal[n:]
check("the core stopped during a check and a restore: both are journalled as unknown, once", sorted(x[1] for x in new) == ["backups.restic_check", "backups.restore"] and all(x[2] is None for x in new)
      and bk5.restore["state"] == "unknown" and bk5.check_state()["state"] == "unknown" and "owner" not in bk5.restore and (again(), len(journal))[1] == n + 2)
bk5.restore = None; bk5.restore_root = tmp / "restore5"; seen = {}; run_, bk5._run = bk5._run, lambda c, a_, t_: (seen.update(json.loads(cf.with_name("restore_running.json").read_text(encoding="utf-8"))) if cf.with_name("restore_running.json").exists() else None, run_(c, a_, t_))[1]
bk5.start_restore("aaaa1111", "docs"); [time.sleep(0.02) for _ in range(300) if bk5.restore["state"] == "running" or cf.with_name("restore_running.json").exists()]
check("a restore is marked on the disk while it runs and not after it", (seen.get("owner") or {}).get("pid") == os.getpid() and not cf.with_name("restore_running.json").exists())
(cf.with_name("restore_running.json")).write_text(json.dumps({"state": "running", "snapshot": "aaaa1111", "started": NOW, "owner": b.os_child.mark()}), encoding="utf-8"); n = len(journal); bk5.recover()
check("a mark of a restore that did finish is only tidied up", len(journal) == n and not cf.with_name("restore_running.json").exists() and bk5.restore["state"] == "done")
real_replace = pathlib.Path.replace
def stuck(p, to):
    if pathlib.Path(to) == cf and stuck.on and json.loads(p.read_text(encoding="utf-8"))["state"] != "running": raise PermissionError("busy")
    return real_replace(p, to)
stuck.on = True; b.pathlib.Path.replace = stuck
try:
    done_ = bk5.run_check("розклад")
    check("the outcome of a check did not get to the disk: it is still known, and a new check may start", json.loads(cf.read_text(encoding="utf-8"))["state"] == "running" and bk5.check_state()["state"] == done_["state"] != "running")
    stuck.on = False; bk5.recover(); check("…and it is written as soon as the file is free", json.loads(cf.read_text(encoding="utf-8"))["state"] == done_["state"] and not bk5._unsaved)
    cf.write_text(json.dumps({"state": "running", "started": NOW - 60, "ok": None, "result": "", "by": "розклад", "owner": GONE}), encoding="utf-8"); stuck.on = True; n = len(journal); bk5.recover(); bk5.recover(); bk5.recover()
    check("a lost check is told once, also when that cannot be written", len(journal) == n + 1 and bk5.check_state()["state"] == "unknown" and "owner" not in bk5.check_state())
    cf.write_text(json.dumps({"state": "done", "started": NOW + 60, "ok": True, "result": "нова", "by": "розклад"}), encoding="utf-8"); stuck.on = False; bk5.recover()
    check("a newer check of another process is not written over", bk5.check_state()["result"] == "нова" and json.loads(cf.read_text(encoding="utf-8"))["result"] == "нова" and not bk5._unsaved)
finally: b.pathlib.Path.replace = real_replace
here_, b.os_child.here = b.os_child.here, lambda m: None
cf.write_text(json.dumps({"state": "running", "started": NOW - 60, "ok": None, "result": "", "by": "розклад", "owner": GONE}), encoding="utf-8"); young = bk5.check_state()["state"]
cf.write_text(json.dumps({"state": "running", "started": NOW - 9e4, "ok": None, "result": "", "by": "розклад", "owner": GONE}), encoding="utf-8"); old = bk5.check_state()["state"]; b.os_child.here = here_
check("its process cannot be looked at: believed to run, but not for ever", young == "running" and old == "unknown")
if os.name == "nt": check("a process of the system is not «gone», only out of sight", b.os_child.here({"pid": 4, "born": 1}) in (None, False) and b.os_child.here(b.os_child.mark(os.getppid())) is True and b.os_child.here({"pid": 999_999_996, "born": 1}) is False)
check("describe still has no paths to secrets", "password" not in json.dumps(bk2.describe()))

# ---- англійська (AH-171) ----
from aihome_cc import i18n
SITE = [{"title": "Архів на Home Assistant", "keeps": "7 останніх архівів; без транскриптів сесій"}, {"title": "Дзеркало на NAS", "keeps": "повна копія без історії версій"},
        {"title": "Restic на NAS", "keeps": "історія версій: 7 днів, 4 тижні, 6 місяців"}]
cyr = lambda v: isinstance(v, str) and any("а" <= ch.lower() <= "я" or ch in "іїєґІЇЄҐ" for ch in v)
texts = [x["title"] for x in SITE] + [x["keeps"] for x in SITE] + [act["title"], act["summary"], act["target"], rec["result"],
         "Помилок не знайдено.", "Перевірку перервано: підсумку немає.", "Перевірка сховища вже виконується.", "Іде відновлення. Перевірте сховище після нього.",
         "Перевірка тривала понад 2 години й була зупинена.", "restic знайшов помилки: Fatal: x", "Не вдалося перевірити: disk gone", "Перевірка сховища restic: Помилок не знайдено.",
         "Сховище зараз зайняте іншим процесом restic (напевно, йде копіювання). Спробуйте пізніше.", "Home Assistant не відповів по SSH: перелік архівів недоступний.",
         "Архівів на Home Assistant не налаштовано.", "Журнал зараз недоступний (сховище не відповідає).", "У журналі немає жодного успішного запуску."]
left = [x for x in texts if cyr(i18n.tr(x, "en"))]
if left: print("не перекладено:", *left, sep="\n  ")
check("english: backup texts are translated", not left)
d_en = i18n.localize(bk2.describe(), "en")
check("english: describe keeps its shape; check result translated", d_en["check"]["result"] == i18n.tr(bk2.describe()["check"]["result"], "en") and len(d_en["targets"]) == 2)

# ---- журнали копій (AH-283) ----
import ast, re as _re
src = ast.parse((pathlib.Path(b.__file__).with_name("backup_run.py")).read_text(encoding="utf-8"))
sample = lambda n: n.value if isinstance(n, ast.Constant) else "".join(str(v.value) if isinstance(v, ast.Constant) else "7" for v in n.values) if isinstance(n, ast.JoinedStr) else None
log_en = lambda x: i18n.tr_log("03:00  " + x, "en")[7:]
said = [sample(a) for n in ast.walk(src) if isinstance(n, ast.Call) and n.args and (getattr(n.func, "attr", "") == "log" or getattr(n.func, "id", "") == "Stop") for a in n.args[:1]]
said = [x.strip() for x in said if x and cyr(x)]
left = [x for x in said if cyr(log_en(x)) and not x.startswith("7:")]
if left: print("журнал копій не перекладено:", *left, sep="\n  ")
check("english: every line the backup runner writes has a translation", len(said) > 25 and not left)
check("english: a summary of several parts", log_en("нових даних: 0.00 ГБ; robocopy OK, код 1") == "new data: 0.00 GB; robocopy OK, code 1"
      and log_en(r"архів зібрано: a_1.tar.gz, файлів 5, 0.00 ГБ; записано C:\x\a_1.tar.gz; старих прибрано: 0") == r"archive built: a_1.tar.gz, files: 5, 0.00 GB; written to C:\x\a_1.tar.gz; old ones removed: 0"
      and log_en("файлів 10, 1.50 ГБ; додано 0.02 ГБ; 12 с") == "files: 10, 1.50 GB; added 0.02 GB; 12 s")
check("english: an unknown part leaves the whole line as it was", log_en("нових даних: 0.00 ГБ; щось своє 5") == "нових даних: 0.00 ГБ; щось своє 5")
check("log lines: only stamped ones are touched, the stamp and the indent stay", i18n.tr_log("2026-12-31 03:00:01    не прочитано: a.db", "en") == "2026-12-31 03:00:01    not read: a.db"
      and i18n.tr_log("копію зроблено", "en") == "копію зроблено" and i18n.tr_log("03:00  копію зроблено", "uk") == "03:00  копію зроблено")
check("english: names people give are not backup lines", all(i18n.tr(x, "en") == x for x in ("Роутер не відповідає", "записано покази", "не прочитано: листи", "12 с")))
check("english: the run header of any job, and a runner that died silently", i18n.tr_run("--- 2026-12-31 03:00:00 · 12.3 с · код 1", "en") == "--- 2026-12-31 03:00:00 · 12.3 s · code 1"
      and i18n.tr_run("--- 2026-12-31 03:00:00 · 0.1 с · своє", "en") == "--- 2026-12-31 03:00:00 · 0.1 с · своє" and log_en("ПОМИЛКА: restic завершився з кодом 1: ") == "ERROR: restic exited with code 1: ")
check("english: a title with a dot and a path with a semicolon", log_en("=== старт: Дім · NAS ===") == "=== started: Дім · NAS ===" and log_en(r"записано D:\a; b\c.gz; старих прибрано: 2") == r"written to D:\a; b\c.gz; old ones removed: 2")
check("english: a copy's summary is translated, the same words elsewhere are not", i18n.localize({"detail": "12 с", "last_ok": 1}, "en")["detail"] == "12 s" and i18n.localize({"detail": "12 с"}, "en")["detail"] == "12 с")
check("the 'lines' of a copy are translated, the 'lines' of a file diff are not", i18n.localize({"lines": ["03:00  копію зроблено"]}, "en") == {"lines": ["03:00  backup complete"]}
      and i18n.localize({"lines": ["+копію зроблено", " записано x"]}, "en") == {"lines": ["+копію зроблено", " записано x"]})

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)

"""Налаштування копій (AH-179): записи, послаблення захисту, справжні архів, дзеркало й restic у тимчасовій теці."""
import datetime, json, logging, os, pathlib, shutil, subprocess, sys, tarfile, time, types
import _env
from aihome_cc import backup_records as br, backup_run as run, backups as b, paths
from aihome_cc.config import Config
from aihome_cc.jobs import JobRegistry
from aihome_cc.checks import CheckRegistry

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name, flush=True)
def refused(fn, *a, part="", **k):
    try: fn(*a, **k)
    except (br.RecordError, b.BackupError) as e: return part in str(e)
    return False

T = _env.DATA / "bk"; T.mkdir(); H = T / "Дім"
def put(rel, data=b"x"): p = H / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data); return p
put("docs/нотатки.md", "привіт".encode()); put("docs/a.txt", b"a" * 5000); put("target/cache.bin"); put("app/node_modules/x.js"); put("log/run.jsonl")
put("cache/CACHEDIR.TAG"); put("cache/big.bin"); put("app/main.py", b"print(1)"); (H / "empty").mkdir(); deep = put("/".join(["глибока-тека-номер"] * 4) + "/f.txt", b"deep")
os.link(H / "docs/a.txt", H / "docs/hard.txt")

NT = os.name == "nt"; ROOT = "C:\\" if NT else "/"
W = _env.local
def rec(**k): return {"title": "Копія", "type": "mirror", "sources": [str(H)], "dest": {"kind": "path", "path": str(T / "nas")}, "schedule": {"daily": "03:00"}, **k}
# ---- перевірка записів ----
r = br.clean(rec(exclude=[" target ", "*.jsonl", "TARGET", str(H / "x/y")]))
check("clean: defaults, exclusions deduplicated", r["max_gb"] == 5 and r["exclude"] == ["target", "*.jsonl", str(H / "x" / "y")] and r["keep"] == {})
for name, k, part in (("no title", {"title": " "}, "Назва"), ("bad type", {"type": "zip"}, "Тип"), ("relative source", {"sources": ["docs"]}, "повний шлях"), ("whole disk", {"sources": [ROOT]}, "Увесь диск"),
        ("escape", {"sources": [W("C:\\a\\..\\b")]}, "повний шлях"), ("no source", {"sources": [""]}, "хоча б одну"), ("nested", {"sources": [str(H), str(H / "docs")]}, "усередині"), ("same names", {"sources": [W("C:\\a\\x"), W("D:\\x")]}, "різні назви"),
        ("copy inside the source", {"dest": {"kind": "path", "path": str(H / "bk")}}, "тій самій"), ("source inside the copy", {"dest": {"kind": "path", "path": str(T)}}, "тій самій"),
        ("mirror over ssh", {"dest": {"kind": "ssh", "host": "h", "path": "/x"}}, "SSH"), ("bad time", {"schedule": {"daily": "25:00"}}, "час"), ("bad day", {"schedule": {"weekly": "some 05:00"}}, "день"),
        ("guard", {"max_gb": 0}, "Запобіжник"), ("wildcard in the middle", {"exclude": ["a*b"]}, "Виключення"), ("relative path exclusion", {"exclude": ["docs\\x"]}, "Виключення")):
    check("refused: " + name, refused(br.clean, rec(**k), part=part))
A = dict(type="archive", keep={"count": 2})
for host, path in (("-oProxyCommand=x", "/x"), ("h;rm", "/x"), ("h", "/x/../y"), ("h", "x"), ("h", "/x;rm -rf /"), ("h", "/$(x)")):
    check(f"ssh refused: {host} {path}", refused(br.clean, rec(**A, dest={"kind": "ssh", "host": host, "path": path})))
check("ssh accepted", br.clean(rec(**A, dest={"kind": "ssh", "host": "homeassistant", "path": "/share/aihome-backup/"}))["dest"]["path"] == "/share/aihome-backup")
check("restic must keep something", refused(br.clean, rec(type="restic", keep={"daily": 0, "weekly": 0, "monthly": 0}), part="хоча б одну"))
old = br.clean(rec(type="restic")); old["id"] = "r"; old["tag"] = "mine"
check("hidden fields survive an edit; the type does not change", br.clean(rec(type="restic", title="Нова"), old)["tag"] == "mine" and refused(br.clean, rec(), old, part="не змінюється"))
weak = lambda **k: br.weaker(old, br.clean(rec(type="restic", **k), old))
check("weaker: nothing for a new time, longer history, higher guard", not weak(schedule={"daily": "05:00"}, keep={"daily": 30, "weekly": 4, "monthly": 6}, max_gb=50))
check("weaker: shorter history, other place, exclusions, weekly", all(len(x) == 1 for x in (weak(keep={"daily": 3, "weekly": 4, "monthly": 6}), weak(dest={"kind": "path", "path": W("E:\\b")}), weak(exclude=["docs"]), weak(schedule={"weekly": "sun 05:00"}))))
check("broken row is skipped, others work", [x["id"] for x in br.load([{"id": "a"}, 7, {**rec(), "id": "ok"}, {**rec(), "id": "ok"}])] == ["ok"])

# ---- виконавець ----
SH = ["target", "node_modules"]
def go(row, shared=SH, plan=False, runner=subprocess.run):
    x = run.Runner(row, shared, plan, run=runner, log=lambda s: None); return x.go(), run.read_state(row["id"]), x
ar = {**br.clean(rec(type="archive", keep={"count": 2}, exclude=["*.jsonl"], dest={"kind": "path", "path": str(T / "arc")})), "id": "arc"}
code, st, x = go(ar, plan=True)
check("plan writes nothing", code == 1 and not (T / "arc").exists() and st == {})
code, st, _ = go(ar)
got = sorted((T / "arc").iterdir()); names = tarfile.open(got[0]).getnames() if got else []
check("archive made, state saved, no leftovers", code == 0 and st["ok"] and st["last_ok"] and len(got) == 1 and got[0].name == f"Дім-{datetime.date.today():%Y%m%d}.tar.gz")
check("archive: exclusions, caches, empty folders, long paths", "Дім/docs/нотатки.md" in names and "Дім/empty" in names and any(n.endswith("/f.txt") for n in names)
      and not any("target" in n or "node_modules" in n or n.endswith(".jsonl") or n.startswith("Дім/cache") for n in names))
check("archive: hard links are whole files", all(tarfile.open(got[0]).getmember(f"Дім/docs/{n}").size == 5000 for n in ("a.txt", "hard.txt")))
for n in ("Дім-20250101.tar.gz", "Дім-20250102.tar.gz", "інше-20250101.tar.gz", "Дім-20250101-моє.tar.gz"): (T / "arc" / n).write_bytes(b"x")
go(ar); left = sorted(p.name for p in (T / "arc").iterdir())
check("rotation keeps N and touches only its own archives", "Дім-20250102.tar.gz" in left and "Дім-20250101.tar.gz" not in left and "інше-20250101.tar.gz" in left and "Дім-20250101-моє.tar.gz" in left)
before = got[0].stat().st_mtime_ns
code, st, _ = go({**ar, "max_gb": 1e-7})
check("archive guard: stopped, old archive intact, alert", code == 1 and st["alert"] and "запобіжником" in st["error"] and got[0].exists() and st["last_ok"]); go(ar)
e = run._Exact(open(H / "docs/a.txt", "rb"), 6000); data = e.read()
check("a file that shrank keeps the archive valid", len(data) == 6000 and e.short); e.f.close()

# архів через SSH: заступник ssh/scp
remote = T / "remote"; remote.mkdir(); cmds = []; net = {"down": False, "cut": False}
def fake(cmd, **k):
    if cmd[0] not in ("ssh", "scp"): return subprocess.run(cmd, **k)
    cmds.append(cmd); R = lambda c=0, o="", e="": types.SimpleNamespace(returncode=c, stdout=o, stderr=e)
    if net["down"]: return R(255, "", "timed out")
    if cmd[0] == "scp":
        d = cmd[-2] and pathlib.Path(cmd[-2]).read_bytes(); (remote / cmd[-1].rsplit("/", 1)[1]).write_bytes(d[:-10] if net["cut"] else d); return R()
    c = cmd[-1]; name = c.split("/")[-1].strip("'")
    if c.startswith("stat"): return R(0, str((remote / name).stat().st_size))
    if c.startswith("mv"): (remote / name).unlink(missing_ok=True); (remote / (name + ".part")).rename(remote / name); return R()
    if c.startswith("rm"): (remote / name).unlink(missing_ok=True); return R()
    return R(0, "\n".join(p.name for p in remote.iterdir()) if c.startswith("ls") else "")
sr = {**br.clean(rec(type="archive", keep={"count": 1}, dest={"kind": "ssh", "host": "h", "path": "/share/b"})), "id": "ssh", "prefix": "дім", "attach": [str(H / "app/main.py")]}
(remote / "дім-20250101.tar.gz").write_bytes(b"x"); (remote / "чуже.tar.gz").write_bytes(b"x")
code, st, _ = go(sr, runner=fake); left = sorted(p.name for p in remote.iterdir())
check("ssh: uploaded, rotated, attachment beside, foreign files kept", code == 0 and left == sorted([f"дім-{datetime.date.today():%Y%m%d}.tar.gz", "чуже.tar.gz", "main.py"]))
net["cut"] = True; (remote / f"дім-{datetime.date.today():%Y%m%d}.tar.gz").write_bytes(b"old")
code, st, _ = go(sr, runner=fake)
check("ssh: a cut upload does not replace the good archive", code == 1 and st["alert"] and (remote / f"дім-{datetime.date.today():%Y%m%d}.tar.gz").read_bytes() == b"old" and not list(remote.glob("*.part")))
net.update(cut=False, down=True); code, st, _ = go(sr, runner=fake)
check("ssh: host down is not an alert by itself", code == 1 and st["alert"] is False and "не відповідає" in st["error"])

# дзеркало
mr = {**br.clean(rec(dest={"kind": "path", "path": str(T / "mir")})), "id": "mir"}
(T / "mir" / "Дім").mkdir(parents=True); (T / "mir" / "Дім" / "чуже.txt").write_text("важливе")
code, st, _ = go(mr)
check("mirror: refuses a folder with someone's files", code == 1 and "вже щось лежить" in st["error"] and (T / "mir" / "Дім" / "чуже.txt").exists())
(T / "mir" / "Дім" / "чуже.txt").unlink()
code, st, _ = go(mr); M = T / "mir" / "Дім"
check("mirror: made without excluded folders", code == 0 and (M / "docs/нотатки.md").exists() and not (M / "target").exists() and not (M / "app/node_modules").exists() and (T / "mir/last-backup.json").exists() and (T / "mir/backup.log").exists())
gone = put("docs/зайве.txt"); go(mr); gone.unlink(); go(mr)
check("mirror: follows deletions", not (M / "docs/зайве.txt").exists())
big = put("docs/big.bin", b"z" * 3_000_000)
code, st, _ = go({**mr, "max_gb": 0.001})
check("mirror guard: too much new data, nothing copied, alert", code == 1 and st["alert"] and "запобіжником" in st["error"] and not (M / "docs/big.bin").exists())
code, st, _ = go(mr); check("mirror recovers, alert cleared", code == 0 and not st["alert"] and (M / "docs/big.bin").exists())
empty = T / "Порожня"; empty.mkdir()
code, st, _ = go({**mr, "sources": [str(empty)]}); check("empty source never wipes the mirror", code == 1 and "порожня" in st["error"] and (M / "docs").exists())
(T / "mir").rename(T / "mir-off"); code, st, _ = go(mr)
check("storage gone: no new empty copy, no alert", code == 1 and not st["alert"] and not (T / "mir").exists()); (T / "mir-off").rename(T / "mir")

# restic
rr = {**br.clean(rec(type="restic", dest={"kind": "path", "path": str(T / "res")})), "id": "res"}
try: run.restic_exe(); have = True
except run.Stop: have = False; print("restic немає: частину пропущено")
if have:
    code, st, _ = go(rr); check("restic: the repository is created only for a new copy", code == 1 and not (T / "res/repo").exists())
    rr["create"] = True; code, st, _ = go(rr)
    check("restic: created and first snapshot made", code == 0 and st["ok"] and (T / "res/repo/config").exists() and (T / "res/restic-password.txt").exists())
    shutil.move(T / "res/repo", T / "res/repo-off"); code, st, _ = go(rr)
    check("restic: a vanished repository is never replaced by an empty one", code == 1 and not (T / "res/repo").exists()); shutil.move(T / "res/repo-off", T / "res/repo")

# ---- служба: завдання, зміна, відновлення ----
cfgp = T / "config.yaml"; conf = Config(cfgp); conf.set("backups", {"records": [ar, mr] + ([rr] if have else []), "exclude": SH})
jr = JobRegistry(logging.getLogger("t"), defs=T / "none.yaml", state=T / "jobs.json", logs=T / "jl"); journal = []
F = types.SimpleNamespace(config=conf, jobs=jr, journal=types.SimpleNamespace(add=lambda *a, **k: journal.append(a)))
bk = b.Backups(F, logging.getLogger("t"), restore_root=T / "restore")
check("jobs are made from the records", {j["id"]: j["schedule"] for j in jr.list()}["backup.arc"] == "щодня о 03:00" and jr._defs["backup.arc"]["command"][-1] == "arc")
d = bk.describe(); byid = {x["id"]: x for x in d["targets"]}
check("describe: fresh from the runner's own log", byid["mir"]["state"] == "ok" and byid["mir"]["restorable"] and byid["arc"]["has_archives"] and "password" not in json.dumps(d))
needs = lambda fn, *a: (lambda: fn(*a))
def reasons(fn, *a, **k):
    try: fn(*a, **k)
    except b.NeedsConfirmation as e: return e.reasons
    return []
jr.due(time.time()); n0 = jr._st["backup.arc"].get("next")
edit = {**[x for x in d["records"] if x["id"] == "arc"][0], "schedule": {"daily": "04:44"}}
bk.save_record(edit); check("new time: job rescheduled at once, file saved", jr._defs["backup.arc"]["daily"] == "04:44" and "next" not in jr._st["backup.arc"] and n0 and Config(cfgp).get("backups.records")[0]["schedule"] == {"daily": "04:44"})
check("fewer archives need a confirmation", len(reasons(bk.save_record, {**edit, "keep": {"count": 1}})) == 1 and bk.records[0]["keep"]["count"] == 2 and bk.save_record({**edit, "keep": {"count": 1}}, True) and bk.records[0]["keep"]["count"] == 1)
src_ = bk.records[0]["sources"]; (T / "more").mkdir(exist_ok=True); bk.save_record({**edit, "sources": [*src_, str(T / "more")]}, confirmed=True); check("the folders were changed: the restore check is told", bool(run.read_state(bk.records[0]["id"]).get("sources_at"))); bk.save_record({**edit, "sources": src_}, confirmed=True)
check("place taken by another copy", refused(bk.save_record, rec(dest={"kind": "path", "path": str(T / "mir" / "sub")}), part="вже займає"))
check("place that does not answer", refused(bk.save_record, rec(dest={"kind": "path", "path": W("Q:\\нема\\тут")}), part="немає"))
bk.save_record(rec(title="Друге", dest={"kind": "path", "path": str(T / "two")}))
new = bk.records[-1]; check("a second mirror is added with its own job", new["id"].startswith("mirror-") and "backup." + new["id"] in jr._defs and not list(T.glob(".mozok-*")))
check("never made: silent at first, a problem after the limit", not bk.problems() and (setattr(bk, "_now", lambda: time.time() + 60 * 3600) or any(k == "backup:" + new["id"] for k, _ in bk.problems())))
bk._now = time.time
bk.delete_record(new["id"]); check("deleted: no record, no job, copies stay", all(x["id"] != new["id"] for x in bk.records) and "backup." + new["id"] not in jr._defs and (T / "mir/Дім").exists())
check("shared exclusions: adding needs a confirmation, removing does not", reasons(bk.save_exclude, SH + ["docs"]) and bk.save_exclude(["target"])["exclude"] == ["target"])
run.write_state("mir", alert=True, error="зупинено запобіжником"); reg = CheckRegistry(T / "checks.json"); b.register(reg, bk)
check("guard reaches the watchdog", reg.get("backups").run(None, {}, True) == [("backup:mir", "Копію «Копія» не зроблено: зупинено запобіжником")] and [x["state"] for x in reg.get("backups").rows() if x["id"] == "backup:mir"] == ["warn"])

def restore(tid, path=""):
    c = bk.copies(tid)[0]; bk._now = lambda t=[time.time()]: t.__setitem__(0, t[0] + 1) or t[0]
    global step; step += 1; t0 = time.time() + step * 2; bk._now = lambda: t0
    bk.start_restore(c["id"], path, "ui", tid)
    while bk.restore["state"] == "running": time.sleep(0.02)
    return bk.restore, pathlib.Path(bk.restore["target"])
step = 0
rs, tg = restore("arc", "docs"); check("restore from an archive: the folder only", rs["ok"] and (tg / "Дім/docs/нотатки.md").read_text(encoding="utf-8") == "привіт" and not (tg / "Дім/app").exists() and (tg / "Дім/docs/hard.txt").stat().st_size == 5000)
rs, tg = restore("mir", "docs/a.txt"); check("restore one file from a mirror", rs["ok"] and [p.name for p in tg.rglob("*") if p.is_file()] == ["a.txt"])
rs, tg = restore("mir", "нема"); check("nothing found → failed, folder removed", not rs["ok"] and not tg.exists())
if have: rs, tg = restore("res", "docs"); print("restic:", rs["result"]) if not rs["ok"] else None; check("restore from restic", rs["ok"] and any(p.name == "нотатки.md" for p in tg.rglob("*")))
check("restore refuses escapes", refused(bk.start_restore, "current", "../x", "ui", "mir", part="відносним"))
evil = T / "arc" / "Дім-20991231.tar.gz"
with tarfile.open(evil, "w:gz") as tar:
    for n in ("Дім/../../evil.txt", "Дім/ok.txt", "/abs.txt"): ti = tarfile.TarInfo(n); ti.size = 1; import io; tar.addfile(ti, io.BytesIO(b"x"))
bk._archives = {}; rs, tg = restore("arc"); check("an archive cannot write outside", [p.name for p in tg.rglob("*") if p.is_file()] == ["ok.txt"] and not (T / "evil.txt").exists() and not (T / "restore/evil.txt").exists())
print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)

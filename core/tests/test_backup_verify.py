"""Перевірка відновлення копій (AH-262): справжні архів, дзеркало й restic у тимчасовій теці."""
import json, logging, os, pathlib, random, re, subprocess, sys, time, types
import _env
from aihome_cc import backup_records as br, backup_run as run, backups as b, backup_verify as v, i18n, paths
from aihome_cc.actions import ActionRegistry, Journal
from aihome_cc.config import Config
from aihome_cc.jobs import JobRegistry

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name, flush=True)
cyr = lambda s: any("а" <= ch.lower() <= "я" or ch in "іїєґ" for ch in s)
log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False

T = _env.DATA / "bv"; T.mkdir(); H = T / "Дім"; H2 = T / "Друга"
OLD = time.time() - 3 * 86400
def put(rel, data=b"x", age=OLD, root=H):
    p = root / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data); os.utime(p, (age, age)); return p
v.MAX_FILE, v.RETRY_SEC = 6000, 0.01
put("docs/нотатки.md", "привіт".encode()); put("docs/a.txt", b"a" * 5000); put("docs/b.bin", os.urandom(4000)); put("app/main.py", b"print(1)")
put("target/cache.bin"); put("log/run.jsonl"); put("docs/empty.txt", b""); put("docs/big.bin", b"z" * 7000); put("docs/fresh.txt", b"new", age=time.time())
put("docs/[x].txt", b"glob")
GOOD = {"Дім/docs/нотатки.md", "Дім/docs/a.txt", "Дім/docs/b.bin", "Дім/app/main.py"}
SH = ["target"]

# ---- вибірка ----
# Файли щойно створено: «час появи» в них свіжий, тож для вибірки його тут не рахуємо (окрема перевірка — нижче).
real_stat = os.stat
class Aged:
    def __init__(self, st): self._st = st
    def __getattr__(self, k): return self._st.st_mtime if k in ("st_birthtime", "st_ctime") else getattr(self._st, k)
v.os = types.SimpleNamespace(**{k: getattr(os, k) for k in dir(os) if not k.startswith("__")}); v.os.stat = lambda p, *a, **k: Aged(real_stat(p, *a, **k))
ex = br.Excludes(SH, ["*.jsonl"])
got = v.sample([str(H)], ex, time.time())
check("sample: only files that must be in the copy — not excluded, empty, big, fresh or with pattern signs in the name", {p["arc"] for p in got} == GOOD)
check("sample: nothing is old enough for a copy made long ago", v.sample([str(H)], ex, OLD - 86400) == [])
two = v.sample([str(H)], ex, time.time(), n=2, rng=random.Random(1))
check("sample: no more than asked", len(two) == 2 and {p["arc"] for p in two} <= GOOD)
ticks = iter(range(0, 10 ** 6, 100))
check("sample: the walk is limited in time", len(v.sample([str(H)], ex, time.time(), limit_sec=150, clock=lambda: next(ticks))) < len(GOOD))
v.os.stat = real_stat
check("sample: a file that appeared after the copy is not expected in it, whatever its date says", v.sample([str(H)], ex, time.time() - 7200) == [])
v.os.stat = lambda p, *a, **k: Aged(real_stat(p, *a, **k))

# ---- справжні копії ----
def rec(**k): return {"title": "Копія", "type": "mirror", "sources": [str(H)], "dest": {"kind": "path", "path": str(T / "nas")}, "schedule": {"daily": "03:00"}, "exclude": ["*.jsonl"], **k}
def go(row): return run.Runner(row, SH, False, run=subprocess.run, log=lambda s: None).go()
ar = {**br.clean(rec(title="Архів", type="archive", keep={"count": 2}, dest={"kind": "path", "path": str(T / "arc")})), "id": "bv-arc"}
mr = {**br.clean(rec(title="Дзеркало", dest={"kind": "path", "path": str(T / "mir")})), "id": "bv-mir"}
put("x/інше.txt", b"second", root=H2)
m2 = {**br.clean(rec(title="Дві теки", sources=[str(H), str(H2)], dest={"kind": "path", "path": str(T / "mir2")})), "id": "bv-mir2"}
never = {**br.clean(rec(title="Ще не робилась", dest={"kind": "path", "path": str(T / "never")})), "id": "bv-never"}
rr = {**br.clean(rec(title="Історія", type="restic", dest={"kind": "path", "path": str(T / "res")})), "id": "bv-res", "create": True}
try: run.restic_exe(); have = True
except run.Stop: have = False; print("restic немає: частину пропущено")
made = [go(x) for x in [ar, mr, m2] + ([rr] if have else [])]
check("the copies are made", made == [0] * len(made))

conf = Config(paths.CONFIG); conf.set("backups", {"records": [ar, mr, m2, never] + ([rr] if have else []), "exclude": SH})
jr = JobRegistry(log, defs=T / "none.yaml", state=T / "jobs.json", logs=T / "jl"); journal = []
F = types.SimpleNamespace(config=conf, jobs=jr, journal=types.SimpleNamespace(add=lambda *a, **k: journal.append(a)),
                          actions=ActionRegistry(Journal(T / "j.jsonl"), log, None))
bk = b.Backups(F, log, restore_root=T / "restore")
clock = [time.time()]
(T / "tmp").mkdir()
ver = v.Verify(bk, log, path=T / "verify.json", now=lambda: clock[0], rng=random.Random(7), tmp_root=str(T / "tmp"))
bk.verify = ver; v.register(F, ver)
IDS = ["bv-arc", "bv-mir", "bv-mir2", "bv-never"] + (["bv-res"] if have else [])

st = ver.state()
check("before the first check: nothing known, nothing to complain about, everything is due",
      set(st["targets"]) == set(IDS) and all(x == {"last": None, "days": 0, "stale": False, "bad": False} for x in st["targets"].values())
      and ver.problems() == [] and sorted(ver.due()) == sorted(IDS) and st["full"] == {"at": None, "due": False})
check("the actions need no confirmation, and the weekly job exists while there are copies",
      {a["id"]: a["risk"] for a in F.actions.list() if a["id"] in (v.ACTION, v.ACTION_FULL)} == {v.ACTION: "safe", v.ACTION_FULL: "confirm"}
      and [j["schedule"] for j in jr.list() if j["id"] == v.JOB] == ["щодня о " + v.AT])

def tree(root): return sorted((str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime) for p in pathlib.Path(root).rglob("*") if p.is_file())
before = {n: tree(T / n) for n in ("arc", "mir", "mir2")}, tree(H), tree(H2)
res = ver.run("тест")
check("archive: read through, every sampled file is the same", res["bv-arc"]["ok"] is True and res["bv-arc"]["matched"] == res["bv-arc"]["checked"] == 4 and res["bv-arc"]["copy"].endswith(".tar.gz"))
check("mirror: restored into a temporary folder and compared", res["bv-mir"]["ok"] is True and res["bv-mir"]["matched"] == 4 and res["bv-mir"]["copy"] == "current")
check("mirror of two folders: paths with the folder name in front", res["bv-mir2"]["ok"] is True and res["bv-mir2"]["matched"] == 5)
if have:
    check("restic: the newest snapshot gives the same files", res["bv-res"]["ok"] is True and res["bv-res"]["matched"] == 4)
check("a copy that was never made is neither good nor bad", res["bv-never"]["ok"] is None and "ще немає" in res["bv-never"]["result"])
check("nothing is changed in the copies or in the folders, and the temporary folder is empty again",
      ({n: tree(T / n) for n in ("arc", "mir", "mir2")}, tree(H), tree(H2)) == before and list((T / "tmp").iterdir()) == [] and not (T / "restore").exists())
check("each check is journalled with its outcome", sorted(str(r[2]) for r in journal if r[1] == v.ACTION) == sorted(str(res[i]["ok"]) for i in IDS))
st = ver.state()
check("after it: remembered, nothing due except the copy that does not exist yet, no problems",
      st["targets"]["bv-mir"]["last"]["matched"] == 4 and ver.due() == ["bv-never"] and ver.problems() == [] and json.loads((T / "verify.json").read_text(encoding="utf-8"))["rows"]["bv-arc"]["ok"] is True)
d = {x["id"]: x for x in bk.describe()["targets"]}
check("the page gets the result with each copy", d["bv-mir"]["verify"]["last"]["ok"] is True and d["bv-mir"]["state"] == "ok" and bk.describe()["verify"]["running"] is False)

# ---- копія, з якої не відновити ----
M = T / "mir" / "Дім"
keep = (M / "docs/a.txt").read_bytes(); (M / "docs/a.txt").write_bytes(b"b" * 5000); (M / "docs/b.bin").unlink()
r = ver.run("тест", ["bv-mir"])["bv-mir"]
check("a damaged mirror is caught: which files, how many", r["ok"] is False and r["differ"] == 1 and r["missing"] == 1 and r["matched"] == 2 and "Дім/docs/" in r["result"])
check("the watchdog hears about it, the page turns to warning, and the check is due again",
      [k for k, _ in bk.problems()] == ["backup:bv-mir:verify"] and {x["id"]: x for x in bk.describe()["targets"]}["bv-mir"]["state"] == "warn" and "bv-mir" in ver.due())
check("other copies were not rechecked", ver.state()["targets"]["bv-arc"]["last"]["at"] == res["bv-arc"]["at"])
(M / "docs/a.txt").write_bytes(keep); (M / "docs/b.bin").write_bytes((H / "docs/b.bin").read_bytes())
(M / "docs/b.bin").unlink()
r = ver.run("тест", ["bv-mir"])["bv-mir"]
check("only missing files: the text says the next copy may fix it", r["ok"] is False and r["missing"] == 1 and r["differ"] == 0 and "наступна копія" in r["result"]
      and not cyr(i18n.tr(r["result"], "en").replace("Дім/docs/b.bin", "")))
go(mr)
r = ver.run("тест", ["bv-mir"])["bv-mir"]
check("after the next copy the check passes and the problem goes away", r["ok"] is True and bk.problems() == [])

arc_file = next((T / "arc").glob("*.tar.gz")); whole = arc_file.read_bytes(); arc_file.write_bytes(whole[: len(whole) // 2])
r = ver.run("тест", ["bv-arc"])["bv-arc"]
check("a cut archive is caught", r["ok"] is False and "пошкоджений" in r["result"] and list((T / "tmp").iterdir()) == [])
arc_file.write_bytes(b"not a gzip at all")
r = ver.run("тест", ["bv-arc"])["bv-arc"]
check("an archive that is not an archive is caught, in plain words, in both languages", r["ok"] is False and "пошкоджений" in r["result"] and not cyr(i18n.tr(r["result"], "en").split(":", 1)[0].replace("Дім", "")))
arc_file.write_bytes(whole[:-8] + bytes([whole[-8] ^ 1]) + whole[-7:])
r = ver.run("тест", ["bv-arc"])["bv-arc"]
check("the sampled files are fine but the checksum of the whole is not: caught", r["ok"] is False and "пошкоджений" in r["result"])
arc_file.write_bytes(whole)
check("and a whole one passes again", ver.run("тест", ["bv-arc"])["bv-arc"]["ok"] is True)

older = arc_file.with_name(re.sub(r"\d{8}", "20200102", arc_file.name)); older.write_bytes(b"old"); os.utime(older, (time.time() + 9e5,) * 2); os.utime(arc_file, (OLD - 9e6,) * 2); bk._archives.clear()
r = ver.run("тест", ["bv-arc"])["bv-arc"]
check("the storage has shuffled the file times: the newest archive is the one its name says", r["copy"] == arc_file.name and r["ok"] is True and r["matched"] == 4)
older.unlink(); os.utime(arc_file); bk._archives.clear()
gone = H / "docs/b.bin"; run.write_state("bv-mir", skipped=[run.long(gone).swapcase() if os.name == "nt" else str(gone)]); (M / "docs/b.bin").rename(T / "b.off")
r = ver.run("тест", ["bv-mir"])["bv-mir"]
check("a file the copy itself could not read is not «missing»", r["ok"] is True and r["missing"] == 0 and r["changed"] == 0 and r["skipped"] == 1 and "тримала інша програма: 1." in r["result"] and not cyr(i18n.tr(r["result"], "en")))
run.write_state("bv-mir", skipped=[str(H / "docs")]); check("…nor one from a folder it could not open", ver.run("тест", ["bv-mir"])["bv-mir"]["ok"] is True)
run.write_state("bv-mir", skipped=[str(gone) + ".bak", str(gone)[:-1], f"open {gone}: busy", str(H / "do")]); check("…a name that only looks alike hides nothing", ver.run("тест", ["bv-mir"])["bv-mir"]["missing"] == 1)
run.write_state("bv-mir", skipped=[], skipped_more=5); check("…when the list did not fit, a missing file proves nothing", (lambda r_: r_["ok"] is None and "забагато" in r_["result"])(ver.run("тест", ["bv-mir"])["bv-mir"]))
run.write_state("bv-mir", sources_at=time.time() + 9); check("…folders changed after the copy: the check waits", (lambda r_: r_["ok"] is None and "Перелік тек" in r_["result"])(ver.run("тест", ["bv-mir"])["bv-mir"])); run.write_state("bv-mir", sources_at=None)
run.write_state("bv-mir", skipped=[], skipped_more=0); check("…but any other one is", ver.run("тест", ["bv-mir"])["bv-mir"]["missing"] == 1); (T / "b.off").rename(M / "docs/b.bin"); ver.run("тест", ["bv-mir"])
check("restic's own words about unread files become plain paths", run.restic_unread('{"message_type":"error","error":{"message":"x"},"during":"archival","item":"\\\\\\\\?\\\\C:\\\\Дім\\\\a.txt"}\nFatal: y\n[1]\n{"message_type":"status"}') == ["C:\\Дім\\a.txt"]
      and run.plain("\\\\?\\UNC\\nas\\b") == "\\\\nas\\b")
def held(p):       # справжній замок Windows: файл відкрито, не ділячись ні з ким
    import ctypes
    f = ctypes.WinDLL("kernel32").CreateFileW; f.restype, f.argtypes = ctypes.c_void_p, [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    return f(str(p), 0x80000000, 0, None, 3, 0, None)
def let(h): import ctypes; ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(h))
if os.name == "nt":
    busy = put("docs/held.bin", b"h" * 100); h_ = held(busy)
    done = [go(ar)] + ([go(rr)] if have else []); let(h_)
    check("a file held by another program: the copy is made and remembers its name", done == [0] * len(done) and all(run.read_state(i)["skipped"] == [str(busy)] for i in ["bv-arc"] + (["bv-res"] if have else [])))
    res_ = ver.run("тест", ["bv-arc"] + (["bv-res"] if have else [])); check("…and the check does not call it lost", all(r["ok"] is True and r["missing"] == 0 and r["skipped"] == 1 for r in res_.values()))
    h_ = held(busy); out_, run.Runner.outdated = run.Runner.outdated, lambda *a: ["немає.tar.gz"]; run.write_state("bv-arc", skipped=[]); failed = go(ar); run.Runner.outdated = out_; let(h_)
    check("old archives could not be removed: the new one still has its own list", failed == 1 and run.read_state("bv-arc")["skipped"] == [str(busy)])
    busy.unlink(); go(ar); arc_file = next((T / "arc").glob("*.tar.gz")); whole = arc_file.read_bytes()
if have:
    sh_, run.Runner.sh = run.Runner.sh, lambda self, cmd, *a: types.SimpleNamespace(returncode=1, stdout="", stderr="зайнято") if "forget" in cmd else sh_(self, cmd, *a)
    run.write_state("bv-res", skipped=["давнє"]); failed = go(rr); run.Runner.sh = sh_
    check("the snapshot is made, tidying up fails: what it skipped is still its own", failed == 1 and run.read_state("bv-res")["skipped"] == []); go(rr)
if have:
    t_res = next(t for t in bk.targets if t["id"] == "bv-res"); snap = bk.copies("bv-res")[0]
    if os.name == "nt":
        rec_low = dict(t_res["rec"], sources=[t_res["rec"]["sources"][0].swapcase()]); full = t_res["rec"]; t_res["rec"] = rec_low
        r = ver.run("тест", ["bv-res"])["bv-res"]; t_res["rec"] = full
        check("the folder is written in another letter case than in the snapshot: still restored", r["ok"] is True and r["matched"] == 4)
    pw = T / "res" / "restic-password.txt"; word = pw.read_text(encoding="ascii"); pw.write_text("other", encoding="ascii"); bk._snaps.clear()
    r = ver.run("тест", ["bv-res"])["bv-res"]
    check("the storage is there but does not open: a failed check with the reason, not «unreachable»", r["ok"] is False and r["result"].startswith("Сховище не відкрилось: ") and "другої" not in r["result"] and not cyr(i18n.tr(r["result"], "en")))
    tries, snaps_ = [], bk.snapshots; pw.write_text(word, encoding="ascii")
    def flaky(*a, **k):
        tries.append(a)
        if len(tries) == 1: raise b.RepoError("Сховище не відкрилось: мережа")
        return snaps_(*a, **k)
    bk.snapshots = flaky; r = ver.run("тест", ["bv-res"])["bv-res"]; bk.snapshots = snaps_
    check("the storage did not open once: asked again, no alarm", r["ok"] is True and len(tries) == 2 and tries[0][0] is True)
    (T / "res/repo/config").rename(T / "cfg"); r = ver.run("тест", ["bv-res"])["bv-res"]; (T / "cfg").rename(T / "res/repo/config")
    check("the folder is there, the storage in it is spoiled: a failed check", r["ok"] is False and r["result"].startswith("Сховище не відкрилось: Fatal") and "{" not in r["result"])
    t_res["rec"] = dict(t_res["rec"], sources=[*t_res["rec"]["sources"], str(H2)]); r = ver.run("тест", ["bv-res"])["bv-res"]; t_res["rec"] = dict(t_res["rec"], sources=t_res["rec"]["sources"][:-1])
    check("a folder added after the snapshot is not expected in it", r["ok"] is True and r["missing"] == 0 and r["checked"] == 4)
    pull_, ver._pull_restic = ver._pull_restic, lambda *a: ((T / "res").rename(T / "res-off"), pull_(*a)); r = ver.run("тест", ["bv-res"])["bv-res"]; ver._pull_restic = pull_; (T / "res-off").rename(T / "res")
    check("the storage goes away in the middle: no verdict", r["ok"] is None and r["result"] == v.OFFLINE)
    (T / "res").rename(T / "res-off"); r = ver.run("тест", ["bv-res"])["bv-res"]; (T / "res-off").rename(T / "res")
    check("the folder is away: unreachable, no alarm", r["ok"] is None and r["result"] == v.OFFLINE)
    pw.write_text(word, encoding="ascii"); keep_exe, bk._run = bk._run, lambda *a, **k: (_ for _ in ()).throw(b.BackupError("Програму restic не знайдено на цьому комп'ютері."))
    r = ver.run("тест", ["bv-res"])["bv-res"]; bk._run = keep_exe
    check("no restic: said in so many words", r["ok"] is None and "restic не знайдено" in r["result"] and not cyr(i18n.tr(r["result"], "en"))); ver.run("тест", ["bv-res"])
read_, ver._read_archive = ver._read_archive, lambda t, n_, p_: ((T / "arc").rename(T / "arc-off"), read_(t, n_, p_))[1]
r = ver.run("тест", ["bv-arc"])["bv-arc"]; (T / "arc-off").rename(T / "arc"); check("…the same for an archive", r["ok"] is None and r["result"] == v.OFFLINE)
ver._read_archive = lambda t, n_, p_: (arc_file.rename(T / "a.off"), read_(t, n_, p_))[1]
r = ver.run("тест", ["bv-arc"])["bv-arc"]; ver._read_archive = read_; check("the archive vanished from a folder that is in place: a failed check", r["ok"] is False and arc_file.name in r["result"])
r = ver.run("тест", ["bv-arc"])["bv-arc"]; (T / "a.off").rename(arc_file); check("copies were made and the folder is empty: a failed check, not «no copy yet»", r["ok"] is False and "їх немає" in r["result"] and not cyr(i18n.tr(r["result"], "en")))
def begun(t, n_, p_): run.write_state("bv-arc", last_start=time.time()); raise v.VerifyError("зник")
st_, ver._read_archive = run.read_state("bv-arc"), begun; r = ver.run("тест", ["bv-arc"])["bv-arc"]; ver._read_archive = read_; run.write_state("bv-arc", last_start=st_["last_start"])
check("a new copy began during the check: a bad result proves nothing", r["ok"] is None and r["result"] == v.BUSY); ver.run("тест", ["bv-arc"])
broken_ = bytearray(whole); mid = len(broken_) // 2; broken_[mid:mid + 40] = b"\xff" * 40; arc_file.write_bytes(bytes(broken_)); r = ver.run("тест", ["bv-arc"])["bv-arc"]; arc_file.write_bytes(whole)
check("damage in the middle of the packed data is caught", r["ok"] is False and "пошкоджений" in r["result"]); ver.run("тест", ["bv-arc"])
check("a bare exit code at the end is translated too", i18n.tr("restic не відновив вибірку: код 3", "en").endswith("code 3"))

# архів на іншій машині читається потоком через ssh — тут його заступає python
picks = v.sample([str(H)], ex, time.time())
real_popen, calls = subprocess.Popen, []
def popen(cmd, **k):
    calls.append(cmd)
    return real_popen([sys.executable, "-c", "import sys,shutil; shutil.copyfileobj(open(sys.argv[1],'rb'), sys.stdout.buffer); sys.exit(int(sys.argv[2]))",
                       str(arc_file), str(popen.code)], **k)
popen.code = 0
v.subprocess = types.SimpleNamespace(Popen=popen, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired)
far = {"archives": {"host": "nas", "dir": "/share/b k"}}
got = ver._read_archive(far, arc_file.name, picks)
check("remote archive: streamed, hashed on the fly, the path is quoted for the remote shell",
      {k: s for k, (s, _) in got.items()} == {p["arc"]: p["size"] for p in picks} and got["Дім/docs/a.txt"][1] == v.sha(H / "docs/a.txt")
      and calls[0][0] == "ssh" and calls[0][-1] == "cat '/share/b k/" + arc_file.name + "'" and "BatchMode=yes" in calls[0])
popen.code = 255
try: ver._read_archive(far, arc_file.name, picks); told = ""
except v.VerifyError as e: told = str(e)
check("remote archive: a failed connection is an error, not a pass", "SSH" in told)
def remote(code, body):
    popen.code = code; src_ = T / "remote.bin"; src_.write_bytes(body); popen.src = src_
    try: ver._read_archive(far, arc_file.name, picks); return "ok"
    except v._Offline: return "away"
    except v.VerifyError as e: return str(e)
    except subprocess.TimeoutExpired: return "late"
def popen(cmd, **k):
    return real_popen([sys.executable, "-c", popen.py or "import sys,shutil; shutil.copyfileobj(open(sys.argv[1],'rb'), sys.stdout.buffer); sys.stdout.flush(); sys.stderr.write('cat: нема такого' * (sys.argv[2] == '1')); sys.exit(int(sys.argv[2]))", str(popen.src), str(popen.code)],
                      **{**k, "env": dict(os.environ, PYTHONIOENCODING="utf-8")})
popen.py = ""; v.subprocess.Popen = popen
check("remote archive: no connection, or a connection lost halfway, is «away»", remote(255, b"") == "away" and remote(255, whole[:900]) == "away")
check("…a damaged one is damaged although ssh is fine", "пошкоджений" in remote(0, whole[:900] + b"\0" * 300_000))
check("…the words of the other machine are told", remote(1, b"") == "Архів не прочитався через SSH: cat: нема такого")
popen.py = "import time; time.sleep(30)"; wait_, v.SSH_SEC = v.SSH_SEC, 0.5; check("…one that hangs is «did not answer in time»", remote(0, b"") == "late"); v.SSH_SEC = wait_
def absent(*a, **k): raise FileNotFoundError(2, "немає")
v.subprocess.Popen = absent
try: ver._read_archive(far, arc_file.name, picks); told = ""
except b.BackupError as e: told = f"{e}. Перевірку відкладено."
check("no ssh program: said in so many words, in both languages", told.startswith("Не вдалося запустити ssh") and i18n.tr(told, "en").startswith("Could not start ssh")); v.subprocess = subprocess

# ---- оригінал змінився, поки йшла перевірка ----
real_pull = ver._read_mirror
def pull_and_touch(t, picks_):
    got_ = real_pull(t, picks_)
    for p in picks_[:pull_and_touch.n]:
        with open(p["full"], "ab") as f: f.write(b"!")
    return got_
ver._read_mirror = pull_and_touch
pull_and_touch.n = 1
r = ver.run("тест", ["bv-mir"])["bv-mir"]
check("a file that changed meanwhile counts neither for nor against", r["ok"] is True and r["changed"] == 1 and r["matched"] == 3 and r["differ"] == 0)
for p in H.rglob("*"):
    if p.is_file() and p.name != "fresh.txt": os.utime(p, (OLD, OLD))
go(mr); pull_and_touch.n = 99
r = ver.run("тест", ["bv-mir"])["bv-mir"]
check("everything changed meanwhile: no verdict, and no alarm", r["ok"] is None and r["matched"] == 0 and bk.problems() == [] and "ще раз" in r["result"])
ver._read_mirror = real_pull
for p in H.rglob("*"):
    if p.is_file() and p.name != "fresh.txt": os.utime(p, (OLD, OLD))
go(mr); go(m2)

def boom(*a, **k): raise RuntimeError("диск")
ver._read_mirror = boom
r = ver.run("тест", ["bv-mir"])["bv-mir"]
check("a crash inside the check is a failed check with a reason, and the temporary folder is still removed", r["ok"] is False and "не вдалося провести: RuntimeError" in r["result"] and list((T / "tmp").iterdir()) == [])
ver._read_mirror = real_pull
check("and it recovers", ver.run("тест", ["bv-mir"])["bv-mir"]["ok"] is True)

# ---- сховище недоступне, копія саме робиться, покинуті тимчасові теки ----
good_at = ver.state()["targets"]["bv-mir"]["last"]["at"]
(T / "mir").rename(T / "mir-off"); (T / "arc").rename(T / "arc-off")
r = ver.run("тест", ["bv-mir", "bv-arc"])
(T / "mir-off").rename(T / "mir"); (T / "arc-off").rename(T / "arc")
check("storage that is away is «no verdict», not a failed restore, and raises no alarm",
      r["bv-mir"]["ok"] is None and r["bv-mir"]["result"] == v.OFFLINE and r["bv-arc"]["ok"] is None and r["bv-arc"]["result"] == v.OFFLINE and bk.problems() == [])
check("«no verdict» does not reset the clock of the last real check, and is tried again next time",
      ver.state()["targets"]["bv-mir"]["last"]["verdict_at"] == good_at and {"bv-mir", "bv-arc"} <= set(ver.due()))
old_st = run.read_state("bv-mir")
run.write_state("bv-mir", last_start=clock[0] - 60, last_end=clock[0] - 3600)
r = ver.run("тест", ["bv-mir"])["bv-mir"]
run.write_state("bv-mir", last_start=old_st.get("last_start"), last_end=old_st.get("last_end"))
check("a copy that is being made right now is not judged", r["ok"] is None and r["result"] == v.BUSY)
import stat
stale = T / "tmp" / "mozok-verify-old"; (stale / "a").mkdir(parents=True); ro = stale / "a" / "ro.bin"; ro.write_bytes(b"x"); os.chmod(ro, stat.S_IREAD)
os.utime(stale, (time.time() - 86400, time.time() - 86400)); (T / "tmp" / "mozok-verify-new").mkdir()
ver.run("тест", ["bv-never"])
check("a temporary folder left by an interrupted run is swept, read-only files included; a fresh one is not touched",
      not stale.exists() and (T / "tmp" / "mozok-verify-new").exists())
(T / "tmp" / "mozok-verify-new").rmdir()
put("/".join(["дуже-глибока-тека-з-довгою-назвою"] * 9) + "/f.txt", b"deep"); go(mr); go(m2)
r = ver.run("тест", ["bv-mir"])["bv-mir"]
check("a path longer than 300 characters is checked like any other", r["ok"] is True and r["matched"] == 5)
real_write = ver._write
def no_write(data): raise OSError("зайнято")
ver._write = no_write
r = ver.run("тест", ["bv-mir"])
ver._write = real_write
check("a state file that cannot be written does not break the run", r["bv-mir"]["ok"] is True)
from aihome_cc.checks import CheckRegistry
reg = CheckRegistry(T / "checks.json"); b.register(reg, bk)
data = ver._read(); keep_row = dict(data["rows"]["bv-arc"]); data["rows"]["bv-arc"]["ok"] = False; ver._write(data)
rows_ = {x["id"]: x["state"] for x in reg.get("backups").rows()}
data["rows"]["bv-arc"] = keep_row; ver._write(data)
check("the overview shows a copy that does not restore", rows_.get("backup:bv-arc:verify") == "warn" and rows_.get("backup:bv-mir") == "ok")
(T / "v3.json").write_text(json.dumps({"since": clock[0] - 100 * 86400}), encoding="utf-8")
run.write_state("bv-never", since=clock[0])
st3 = v.Verify(bk, log, path=T / "v3.json", now=lambda: clock[0]).state()["targets"]
check("a record added later is not «long unchecked» from its first day", st3["bv-never"]["stale"] is False and st3["bv-arc"]["stale"] is True)

# ---- запуск зі сторінки ----
n_j = len(journal)
rec_ = F.actions.run(v.ACTION, "ui", {"target": "bv-mir2"})
for _ in range(600):
    if not ver.running: break
    time.sleep(0.05)
check("the button starts it in the background for one copy", rec_["ok"] is True and not ver.running and [r[3].split("»")[0] for r in journal[n_j:] if r[1] == v.ACTION] == ["Перевірка відновлення копії «Дві теки"])
holder = subprocess.Popen([sys.executable, "-X", "utf8", "-c", "import sys,pathlib; from aihome_cc import sole_writer; k = sole_writer.take(sys.argv[1], pathlib.Path(sys.argv[2])); print(k is not None, flush=True); sys.stdin.read()",
                           ver._name, str(T)], cwd=str(_env.CORE), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
held = holder.stdout.readline().strip() == b"True"
check("a second run at the same time is refused, also when the first one is another process: the page sees it running", held and ver.running and ver.state()["running"]
      and F.actions.run(v.ACTION, "ui", {})["ok"] is False and ver.scheduled() is None)
holder.kill(); holder.wait()
thr, v.threading.Thread = v.threading.Thread, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no threads"))
try: ver.start(); told = ""
except v.VerifyError as e: told = str(e)
finally: v.threading.Thread = thr
check("no thread was given: said, and the lock is free again", "не вдалося запустити" in told and not ver.running)
import threading as th_
writers = [th_.Thread(target=lambda i=i: [v.Verify(bk, log, path=T / "verify.json", now=lambda: clock[0]).mark_full("t") for _ in range(5)]) for i in range(4)]
rows_was = ver._read()["rows"]; [w.start() for w in writers]; [w.join() for w in writers]; check("several writers at once lose nothing", ver._read()["rows"] == rows_was)
def bump():
    x = v.Verify(bk, log, path=T / "verify.json", now=lambda: clock[0])
    for _ in range(3):
        with x._file(): d = x._read(True); time.sleep(0.02); x._write(dict(d, n=d.get("n", 0) + 1))
writers = [th_.Thread(target=bump) for _ in range(4)]; [w.start() for w in writers]; [w.join() for w in writers]; check("…and each waits for the other", ver._read()["n"] == 12)
d_ = ver._read(); d_.pop("full"); d_.pop("n"); ver._write(d_)
rt_ = pathlib.Path.read_text
def locked(p, *a, **k):
    if p.name == "verify.json": raise PermissionError("busy")
    return rt_(p, *a, **k)
pathlib.Path.read_text = locked
try: ver.mark_full("t"); told = "written"
except OSError: told = "refused"
finally: pathlib.Path.read_text = rt_
check("a busy file is not an empty one: nothing is written over it", told == "refused" and ver._read()["rows"] == rows_was)
check("the other process died: nothing is left behind", not ver.running)
try: F.actions.run(v.ACTION_FULL, "mcp:Agent", {}); asked = False
except PermissionError: asked = True
check("«full restore tested» is a person's statement: it needs a confirmation", asked and ver.state()["full"]["at"] is None)

# ---- час ----
clock[0] += 28 * 86400
check("after four weeks the checks are due again, but it is not a problem yet", set(ver.due()) == set(IDS) and ver.problems() == [])
clock[0] += 18 * 86400
keys = [k for k, _ in ver.problems()]
check("a check that has not run for too long is a problem for every copy, with the number of days",
      sorted(keys) == sorted(f"backup:{i}:verify" for i in IDS) and all("46 дн." in t for _, t in ver.problems()) and {x["id"]: x for x in bk.describe()["targets"]}["bv-mir"]["state"] == "warn")
clock[0] += 330 * 86400
check("once a year: a reminder about a full restore elsewhere", "backup:full-restore" in [k for k, _ in ver.problems()] and ver.state()["full"]["due"])
n_j = len(F.actions.journal.tail(1000))
check("marking it done silences the reminder for a year and is journalled once", F.actions.run(v.ACTION_FULL, "ui", {}, confirmed=True)["ok"] is True and "backup:full-restore" not in [k for k, _ in ver.problems()]
      and [r["action"] for r in F.actions.journal.tail(1000)][:len(F.actions.journal.tail(1000)) - n_j] == [v.ACTION_FULL] and ver.state()["full"]["at"] == clock[0]
      and not any(r[1] == v.ACTION_FULL for r in journal))
clock[0] += 366 * 86400
check("and a year later it comes back", ver.state()["full"]["due"])

# ---- англійська ----
for text in [t for _, t in ver.problems()] + [r[3] for r in journal if r[1] in (v.ACTION, v.ACTION_FULL)] + [a["title"] for a in F.actions.list()] + [a["summary"] for a in F.actions.list()]:
    en = i18n.tr(text, "en")
    for name in ("Архів", "Дзеркало", "Дві теки", "Ще не робилась", "Історія", "Копія", "Дім/docs/b.bin", "Дім/docs/a.txt", "Дім"):
        en = en.replace(name, "")
    check("english: " + text[:60], not cyr(en))

# ---- без копій ----
bk2 = b.Backups(types.SimpleNamespace(config=Config(T / "empty.yaml"), jobs=JobRegistry(log, defs=T / "none.yaml", state=T / "jobs2.json", logs=T / "jl2"),
                                      journal=F.journal, actions=ActionRegistry(Journal(T / "j2.jsonl"), log, None)), log, restore_root=T / "restore2")
ver2 = v.Verify(bk2, log, path=T / "verify2.json"); bk2.verify = ver2; v.register(bk2.facade, ver2)
check("no copies kept by Mozok: no job, no problems, the button says why", all(j["id"] != v.JOB for j in bk2.facade.jobs.list()) and ver2.problems() == []
      and bk2.facade.actions.run(v.ACTION, "ui", {})["ok"] is False)
(T / "verify3.json").write_text("{broken", encoding="utf-8")
check("a spoiled state file is started afresh, not a crash", v.Verify(bk2, log, path=T / "verify3.json").state()["targets"] == {})

# ---- завдання за розкладом: окремий процес із тими самими налаштуваннями ----
# Файли тесту щойно створено, тож для справжнього «часу появи» вони замолоді: процес має чесно сказати «звіряти нічого».
def scheduled():
    return subprocess.run([sys.executable, "-X", "utf8", "-m", "aihome_cc.backup_verify"], cwd=str(_env.CORE), capture_output=True, timeout=600,
                          env=dict(os.environ, PYTHONIOENCODING="utf-8"))
p = scheduled()
rows = json.loads(v.FILE.read_text(encoding="utf-8")).get("rows", {}) if v.FILE.exists() else {}
check("the scheduled run reads the same settings and saves the outcome where the page reads it",
      p.returncode == 0 and set(rows) == set(IDS) and all(r["by"] == "розклад" for r in rows.values()) and rows["bv-never"]["ok"] is None
      and rows["bv-mir"]["ok"] is None and "звіряти нічого" in rows["bv-mir"]["result"])
data = json.loads(v.FILE.read_text(encoding="utf-8")); data["rows"]["bv-mir"].update(ok=True, at=time.time()); v.FILE.write_text(json.dumps(data), encoding="utf-8")
p = scheduled()
again = json.loads(v.FILE.read_text(encoding="utf-8"))["rows"]
check("the next run rechecks only what is still due: a checked copy is left alone, one without a verdict is tried again",
      p.returncode == 0 and again["bv-mir"]["at"] == data["rows"]["bv-mir"]["at"] and again["bv-never"]["at"] > rows["bv-never"]["at"])
data["rows"]["bv-mir"].update(ok=False, at=time.time()); v.FILE.write_text(json.dumps(data), encoding="utf-8")
p = scheduled()
check("a failed check is repeated at the next run", json.loads(v.FILE.read_text(encoding="utf-8"))["rows"]["bv-mir"]["at"] > data["rows"]["bv-mir"]["at"])

print(f"{ok} ok, {fail} fail"); raise SystemExit(bool(fail))

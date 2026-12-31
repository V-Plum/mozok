"""AH-321: ядро не пускає агентів поруч із кодом, який вони могли б підмінити."""
import os, pathlib, tempfile
import _env  # noqa: F401 — ізольована тека даних
if os.name == "nt":
    print("0 ok, 0 fail (лише Linux)"); raise SystemExit(0)
from aihome_cc import i18n, os_trust as O

ok = fail = 0
def check(name, cond, detail=""):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name, detail)
os.umask(0o022)
tmp = pathlib.Path(tempfile.mkdtemp()); house = tmp / "house"; (house / "sub").mkdir(parents=True); f = house / "sub/run.py"; f.write_text("x")
out = pathlib.Path(tempfile.mkdtemp()); (out / "lib").mkdir(); lib = out / "lib/x.py"; lib.write_text("x")
def why(*places, defs=()): return O.refusal(places or (house,), defs)
def bad(place, mode, *a, **k):
    """Чи помічено саме це місце, коли його права такі; потім права повернуто."""
    was = place.stat().st_mode & 0o7777; place.chmod(mode)
    try: return f"({place})" in why(*a, **k)
    finally: place.chmod(was)
check("own folder is fine, /tmp above it too", why() == "", why())
check("a file anyone may write", bad(f, 0o666)); check("a folder anyone may write", bad(house / "sub", 0o777)); check("a sticky one still lets others add files", bad(house / "sub", 0o1777))
check("a folder above", bad(tmp, 0o777)); check("nothing is left wrong by the probes", why() == "", why())
# ---- посилання ----
(house / "link").symlink_to(out / "lib"); check("a link to a good folder", why() == "", why())
check("what is inside the linked folder", bad(lib, 0o666)); check("and the folder above it", bad(out, 0o777))
(out / "hop").symlink_to(out / "lib"); (house / "link").unlink(); (house / "link").symlink_to(out / "hop"); check("every hop of a chain", bad(out, 0o777) and why() == "")
(house / "link").unlink(); (house / "gone").symlink_to("/no/such"); check("a dangling link runs nothing", why() == "")
(house / "gone").unlink(); (house / "gone").symlink_to(out / "not-yet"); check("a link to what others may create", bad(out, 0o777) and why() == ""); (house / "gone").unlink()
(house / "loop").symlink_to(house / "loop"); (house / "up").symlink_to(house); check("loops end", why() == ""); (house / "loop").unlink()
(tmp / "alias").symlink_to(house); check("a folder reached by a link", why(tmp / "alias") == "" and bad(f, 0o666, tmp / "alias"))
check("no such place: nobody can make it", why(tmp / "none", None) == "")
if os.getuid():
    out.chmod(0); (house / "x").symlink_to(out / "lib"); said = why(); out.chmod(0o700); (house / "x").unlink()
    check("what cannot be read is not trusted, and it is said so", "не читається" in said and i18n.tr(said, "en").endswith("cannot be read."), said)
real, O.MAX_FILES = O.MAX_FILES, 2; said = why(); O.MAX_FILES = real
check("too many files is its own reason", "забагато файлів" in said and "too many files" in i18n.tr(said, "en"), said)
said = ""; f.chmod(0o666); said = why(); f.chmod(0o644); check("the reason has English", i18n.tr(said, "en").startswith("Mozok runs code from a folder another user can change (" + str(f)), said)
# ---- завдання ----
job = [{"command": ["python", "run.py"], "cwd": str(house / "sub")}]; near = house / "sub/near.py"; near.write_text("x")
check("a job's folder with everything a script may import", bad(near, 0o666, None, defs=job) and why(None, defs=job) == "")
job = [{"native": {"command": ["/usr/bin/env", str(f), 5]}}]; check("the folder of a script named by its path", bad(near, 0o666, None, defs=job) and why(None, defs=job) == "", why(None, defs=job))
data = out / "data"; data.mkdir(); data.chmod(0o777); check("where a job writes its data is not code", why(None, defs=[{"command": ["/bin/cp", str(f), str(data), "-o", "/dev/null"]}]) == "", why(None, defs=[{"command": ["/bin/cp", str(f), str(data), "-o", "/dev/null"]}]))
check("a program anyone may put into a shared folder", why(None, defs=[{"command": "/dev/shm/nobody-made-this"}]) != "")
import grp, pwd
class G: gr_mem = ["ghost"]
real, grp.getgrgid = grp.getgrgid, lambda gid: G; O._private_group.cache_clear(); check("an unknown member of a group is a stranger", O._private_group(os.getgid()) is False); grp.getgrgid = real; O._private_group.cache_clear()
def job_why(*cmd, **k): return why(None, defs=[{"command": list(cmd), **k}])
plain = data / "job"; plain.write_text("x")
for cmd in (["/bin/bash", str(plain)], ["/usr/bin/env", "python3", "-X", "utf8", str(plain)], ["/usr/bin/env", "node", "-r", str(plain), "/bin/true"], ["/bin/bash", "-e", str(plain)], ["/bin/echo", "/dev/shm/later.py"], ["/bin/sh", "/dev/shm/later"]): check(f"code by any name: {cmd[1:]}", job_why(*cmd) != "")
check("data of a script is still data", job_why("/usr/bin/env", "python3", "-O", str(f), str(plain)) == "" and job_why("/usr/bin/env", "python3", str(f), str(plain)) == "" and job_why("/usr/bin/env", "python3", "-m", "json.tool", str(plain)) == "", job_why("/usr/bin/env", "python3", str(f), str(plain)))
if os.getuid(): data.chmod(0); check("a script the core cannot see is not trusted", job_why("/usr/bin/env", "python3", str(data / "x.py")) != "" and job_why("/bin/echo", str(data / "x")) != ""); data.chmod(0o777)
said = why(None, defs=[{"id": "odd", "command": ["/bin/cp", "/ok/a\0b"]}]); check("what cannot be understood is refused, not a crash", "odd (ValueError)" in said and "cannot be read" in i18n.tr(said, "en"), said)
check("odd jobs do no harm", why(None, defs=[{"command": None}, {"native": None}, {"command": [], "cwd": 5}, {"command": "/bin/sh"}]) == "")
# ---- нові завдання на ходу ----
import logging
from aihome_cc import jobs as J
log = logging.getLogger("t"); log.disabled = True
defs = tmp / "jobs.yaml"; text = "jobs:\n  - {id: %s, title: A, kind: native, manual: true, command: [/bin/true]}\n"; defs.write_text(text % "one")
reg = J.JobRegistry(log, defs=defs, state=tmp / "jobs.json", logs=tmp / "logs"); reg.vet = lambda d: "ні" if d.get("id") == "two" else ""
defs.write_text(text % "two" + (text % "good").split("\n", 1)[1]); os.utime(defs, (1, 1)); reg.reload(); check("a job others could change is not taken, the rest are", [d["id"] for d in reg.definitions()] == ["good"], reg.definitions())
check("and the owner is told", any("не запускається" in t for _, t in reg.told()))
try: reg.add_defs("p", [{"id": "two", "title": "A", "command": ["/bin/true"], "manual": True}]); reg.vet = None
except ValueError: check("a plugin's job is checked too", False)
reg.vet = lambda d: "ні"
try: reg.add_defs("p", [{"id": "x", "title": "A", "command": ["/bin/true"], "manual": True}]); check("a plugin's job is checked too", False)
except ValueError as e: check("a plugin's job is checked too", str(e) == "ні")
clock = [1e9]; reg = J.JobRegistry(log, defs=tmp / "none.yaml", state=tmp / "jobs2.json", logs=tmp / "logs", now=lambda: clock[0]); reg._defs_path = defs; no = ["ні"]; reg.vet = lambda d: no[0] if d["id"] == "two" else ""
defs.write_text((text % "two").replace("title: A, ", "") + (text % "good").split("\n", 1)[1]); os.utime(defs, (3, 3)); reg.told(); reg.reload(); check("a refused job without a title stops nobody", [t for _, t in reg.told()] == ["Завдання «two» не запускається. ні"] and [d["id"] for d in reg.definitions()] == ["good"])
clock[0] += 61; reg.reload(); check("the same refusal is told once", reg.told() == [])
no[0] = ""; reg.reload(); check("not looked at each time", len(reg.definitions()) == 1); clock[0] += 61; reg.reload(); check("a job comes back when its rights are fixed", len(reg.definitions()) == 2)
reg.vet = None
defs.write_text(text % "three"); os.utime(defs, (2, 2)); reg.reload(); check("good ones are", "three" in [d["id"] for d in reg.definitions()], reg.definitions())
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

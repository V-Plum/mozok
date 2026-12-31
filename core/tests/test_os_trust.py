"""AH-321: ядро не пускає агентів поруч із кодом, який вони могли б підмінити."""
import os, pathlib, tempfile
import _env  # noqa: F401 — ізольована тека даних
if os.name == "nt":
    print("0 ok, 0 fail (лише Linux)"); raise SystemExit(0)
from aihome_cc import os_trust as O

ok = fail = 0
def check(name, cond, detail=""):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name, detail)
os.umask(0o022)
tmp = pathlib.Path(tempfile.mkdtemp()); house = tmp / "house"; (house / "sub").mkdir(parents=True); f = house / "sub/run.py"; f.write_text("x")
check("own folder is fine, /tmp above it too", O.problem(house) == "", O.problem(house))
f.chmod(0o666); check("a file anyone may write", O.problem(house) == str(f)); f.chmod(0o644)
(house / "sub").chmod(0o777); check("a folder anyone may write", O.problem(house) == str(house / "sub")); (house / "sub").chmod(0o1777)
check("a sticky one still lets others add files", O.problem(house) == str(house / "sub")); (house / "sub").chmod(0o755)
tmp.chmod(0o777); check("a folder above", O.problem(house) == str(tmp)); check("above a named program", O.refusal([], [str(f)]) != ""); tmp.chmod(0o700)
out = pathlib.Path(tempfile.mkdtemp()); (out / "x.py").write_text("x"); (house / "link").symlink_to(out / "x.py")
check("a link to a good place", O.problem(house) == ""); (out / "x.py").chmod(0o666); check("a link to a bad place", O.problem(house) == str(out / "x.py"))
(house / "link").unlink(); (house / "gone").symlink_to("/no/such"); check("a dangling link runs nothing", O.problem(house) == "")
(tmp / "alias").symlink_to(house); check("a folder reached by a link", O.problem(tmp / "alias") == ""); check("no such folder is not trusted", O.problem(tmp / "none") != "")
check("programs named in jobs", O.programs([{"command": ["python", "/a/b.py", 5], "cwd": "/a"}, {"native": {"command": "/c/d"}}, {"native": None}]) == ["/a/b.py", "/a", "/c/d"])
check("a good system is allowed", O.refusal([house, None, tmp / "none"], ["/bin/sh", "/no/such"]) == "")
from aihome_cc import i18n
os.chmod(house, 0o777); text = O.refusal([house]); os.chmod(house, 0o755)
check("the reason names the place and has English", str(house) in text and i18n.tr(text, "en").startswith("Mozok runs code"), text)
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

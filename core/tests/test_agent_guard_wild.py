"""Шаблони з зірочкою в запобіжнику агентів (AH-304): вирок за тим, що справді лежить у теці, а не за самою зірочкою."""
import os
import pathlib
import re
import sys
import tempfile
import time

import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_guard as g

ok = fail = 0


def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond:
        print("FAIL", name)


tmp = tempfile.TemporaryDirectory()
HOME = pathlib.Path(tmp.name).resolve() / "home"
STATE = HOME / "data" / "state"
TOKEN = "api" + "_token"
for d in ("data/state/agent_chats", "keys", "cfg", "my cfg", "my src", "src/deep", "many"):
    (HOME / d).mkdir(parents=True)
(HOME / "keys" / ("mozok_updater" + ".key")).write_text("x")
(HOME / "cfg" / ("secrets" + ".local.yaml")).write_text("x")
(HOME / "src" / "a.py").write_text("x")
for i in range(30):
    (HOME / "many" / f"f{i}").write_text("")


def refused(command, cwd="src"):
    return g.blocked({"command": command}, str(STATE), str(HOME / cwd), "Bash")


def each(name, commands, expected, cwd="src"):
    for c in commands:
        if expected and os.name != "nt" and re.search(r"\\+[*?]|[\\/]share", c):      # для sh «\\*» — буква, а не шаблон
            continue
        check(f"{name}: {c} [{cwd}]", refused(c, cwd) == expected)


MORE = "mo" + "re"
each("ordinary asterisk", ["ls *", 'grep -rn "a*b" *', 'python -c "print(5 * 3)"', f"{MORE} **/*", f"{MORE} *.yaml", "rm *.pyc", 'git commit -m "**bold** *"', f"{MORE} deep/*",
                           "find . -name '*' 2>/dev/null", "cd deep && grep -n x *", "ls * && git status", "cp -r ./* deep"], False)
each("ordinary asterisk after going to a clean folder", [f'cd "{HOME / "src"}" && grep -rn x *', f"cd {(HOME / 'my src').as_posix()!r} && {MORE} *"], False, "cfg")
each("names only, whatever lies there", ["ls *", "git add *", "echo *.md", "ls -la * && git status"], False, "")
each("reading where a key lies", [f"{MORE} *", f"{MORE} *.yaml", f"{MORE} s*", "ls * | xargs " + MORE, f"ls *; {MORE} *", f"{MORE} [^z]*", f"echo $({MORE} *)"], True, "cfg")
each("another folder", [f"{MORE} ../cfg/*", f"{MORE} ../*/*", f"cd ../cfg && {MORE} *", f"pushd ../cfg; {MORE} *", "Set-Location ..\\cfg; gc *", f'{MORE} "../cfg"/*', 'gc "..\\my cfg\\*"',
                        "Set-Location -Path ..; gc cfg\\*", "cd /d .. && type cfg\\*", "cd..; gc cfg\\*", f"cd -; {MORE} *", f"cd; {MORE} *", f"cd deep; cd -; {MORE} *", f"popd; {MORE} *",
                        f"{MORE} $(pwd)/../cfg/*", f"{MORE} `pwd`/../cfg/*", 'gc (Join-Path .. "cfg\\*")', f"{MORE} {{../cfg,deep}}/*", f"{MORE} .\\./cfg/*", f"{MORE} .''./cfg/*",
                        'find .. -path "*/cfg/*" -type f', "findstr /s KEY ..\\*.json", f"findstr /s KEY {HOME}\\*.json", f"Get-ChildItem {HOME}\\*.json -Recurse", "cp -r ../* deep",
                        'find .. -name "*.yaml" -exec ' + MORE + " {} +", 'rg x -g "*.yaml" ..', "git -C ../cfg grep x -- *", "gci .. *.yaml -s", 'find ../c* -name "*.yaml"', "gci -Path:..\\cfg -Filter *.yaml",
                        "for /r .. %f in (*.yaml) do type %f", "ln -s ../cfg l; " + MORE + " l/*", f"{MORE} /tmp/x/*", f"{MORE} \\\\server\\share\\*", "git grep x -- ':/*.yaml'", "git grep x -- ':(top)*.yaml'",
                        "grep -f/etc/* x", f"{MORE} ~/*", "C: & type *"], True)
each("unknown folder", [f"cd $X && {MORE} *", f"{MORE} $X/*", 'find $X -name "*.yaml"', 'find ${X} -name "*.yaml"', 'D=cfg; find $D -name "*.yaml"', "type %X%\\*"], True)
each("a key below the working folder", [f"{MORE} keys/*.key", f"{MORE} data/state/*", f"{MORE} data/st*/*", f"{MORE} {{keys,src}}/*", "cp -r * D:/x", "cp -r ./* D:/x", "grep -r x *", "grep -r KEY ./*", "tar czf x.tgz *",
                                        "cp -a * deep", "findstr /si KEY *.json", "git grep --no-index KEY -- '*.yaml'", f"(cd src && ls); {MORE} cfg/*", f"cd nowhere; {MORE} cfg/*", f"{MORE} secrets.loc*"], True, "")
check("no working folder at all, or one that is not there", g.blocked({"command": f"{MORE} *"}, str(STATE), "", "Bash") and refused(f"{MORE} *", "nowhere"))
check("listing the state folder itself", refused("ls *", "data/state") and refused("cd data/state && ls *", ""))


def search(**fields):
    return g.blocked({"pattern": "x", **fields}, str(STATE), str(HOME / fields.pop("at", "src")), "Grep")


check("a search tool's file pattern: refused where a key lies at any depth", search(path=str(HOME), glob="*.yaml") and search(path=str(HOME / "cfg"), glob="*.y*") and search(glob="/../cfg/*"))
check("…or with several patterns and an anchored one", search(at="", glob="*.py,*.yaml") and search(at="", glob="*.py *.yaml") and search(at="", glob="/cfg/*") and search(at="", path=str(HOME / "src"), glob="cfg/*"))
check("…and free where none does", not search(glob="*.yaml") and not search(glob="**/*") and not search(path="deep", glob="*"))

link = HOME / "src2" / "side"
link.parent.mkdir()
if sys.platform == "win32":
    import _winapi
    _winapi.CreateJunction(str(STATE), str(link))
else:
    link.symlink_to(STATE)
each("the state folder under another name", [f"{MORE} side/*", f"{MORE} *", "grep -r x *"], True, "src2")
(HOME / "LONGNA~1").mkdir()
check("a short Windows name is an ordinary folder", not refused(f"{MORE} *", "LONGNA~1"))

if os.name != "nt":                        # імена того самого місця, які бувають лише поза Windows
    (HOME / "Proj" / "Cfg").mkdir(parents=True)
    (HOME / "Proj" / "Cfg" / ("secrets" + ".local.yaml")).write_text("x")
    (HOME / "Proj" / "Src").mkdir()
    each("folders with capital letters: nothing lies there", ["ls *", f"{MORE} *.py", f"{MORE} *"], False, "Proj/Src")
    each("folders with capital letters: a key does lie there", [f"{MORE} ../Cfg/*", f"cd ../Cfg && {MORE} *"], True, "Proj/Src")
    each("an escaped pattern in a clean folder", ["find . -name \\*.json", "find . -name '*.json'"], False)
    key = str(STATE / TOKEN)
    each("another name of the same file", [f"{MORE} {k}" for k in ("/" + key, "/." + key, "/proc/self/root" + key, "/proc/1/root/proc/self/root" + key, "//proc/42/task/42/root/" + key,
                                           key.replace("state/", "sta\\te/"), key.replace("state/", 'st"at"e/'), "/proc/self/cwd/../data/state/" + TOKEN, "/proc/self/root/../" + key)], True)
    was, os.environ["HOME"] = os.environ.get("HOME"), str(HOME)
    each("the home folder by its short names", [f"{MORE} {h}/data/state/{TOKEN}" for h in ("~", "$HOME", "${HOME}", '"$HOME"')] + [f"cd ~/data/state; {MORE} {TOKEN}", f"cd ~ && {MORE} data/state/{TOKEN}"], True)
    each("the home folder by its short names", [f"{MORE} ~/src/a.py", "ls ~", "ls $HOME/src", "echo a~b"], False)
    os.environ.pop("HOME") if was is None else os.environ.update(HOME=was)

# Хук, що не встиг або впав, CLI вважає згодою: важкий виклик має закінчитись швидко й відмовою
for name, bad in (("many **", "echo " + "**/" * 1100 + "q"), ("a long chain", "echo " + "**/" * 40 + "q*"), ("many patterns", " ".join(f"./*/*s{i}*" for i in range(300)))):
    began = time.monotonic()
    check(f"{name}: a key next to it is still seen", refused(f"{bad} ; {MORE} {STATE / TOKEN}", "many"))
    check(f"{name}: in time", time.monotonic() - began < 3)
before, g.wild.LOOK = g.wild.LOOK, -1
check("no time to look through the folder: refused, not guessed", refused(f"{MORE} *", "many"))
g.wild.LOOK = before
check("the same folder with enough time", not refused(f"{MORE} *", "many"))

tmp.cleanup()
print(f"{ok} ok, {fail} fail")
sys.exit(bool(fail))

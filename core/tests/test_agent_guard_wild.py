"""Шаблони з зірочкою в запобіжнику агентів (AH-304): вирок за тим, що справді лежить у теці, а не за самою зірочкою."""
import os
import pathlib
import sys
import tempfile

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
for d in ("data/state/agent_chats", "keys", "cfg", "src/deep", "many"):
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
        check(f"{name}: {c} [{cwd}]", refused(c, cwd) == expected)


each("ordinary asterisk", ["ls *", 'grep -rn "a*b" *', 'python -c "print(5 * 3)"', "more **/*", "more *.yaml", "rm *.pyc", 'git commit -m "**bold** *"'], False)
each("ordinary asterisk", ["ls *", "git add *", "echo *.md"], False, "")
each("a key does lie there", ["more *", "more *.yaml", "more s*"], True, "cfg")
each("a key does lie there", ["more ../cfg/*", "more ../*/*", "cd ../cfg && more *", "pushd ../cfg; more *", "Set-Location ..\\cfg; gc *"], True)
each("a key does lie there", ["more keys/*.key", "more data/state/*", "more data/st*/*", "more {keys,src}/*"], True, "")
each("the pattern goes down the tree or belongs to another folder",
     ['find .. -name "*.yaml" -exec more {} +', 'rg x -g "*.yaml" ..', "git -C ../cfg grep x -- *", "more ../**/*.yaml"], True)
each("the pattern goes down the tree", ["cp -r * D:/x", "grep -r x *", "tar czf x.tgz *"], True, "")
each("unknown folder", ["cd $X && more *", "more $X/*", 'find $X -name "*.yaml"', *(["more ~/*"] if os.name == "nt" else [])], True)      # у Linux домашня тека відома: дивимось, що в ній лежить
check("no working folder at all", g.blocked({"command": "more *"}, str(STATE), "", "Bash"))
each("the pattern names a key itself, the file need not exist", ["more secrets.loc*", "more nowhere/mozok_upd*"], True)
check("a search tool's file pattern works at every depth", g.blocked({"pattern": "x", "path": str(HOME), "glob": "*.yaml"}, str(STATE), str(HOME / "src")))
check("and is free where no key lies", not g.blocked({"pattern": "x", "glob": "*.yaml"}, str(STATE), str(HOME / "src")))

if os.name != "nt":                        # імена того самого місця й регістр тек, які бувають лише поза Windows
    token = STATE / g.STATE_FILES[0]
    (HOME / "Proj" / "Cfg").mkdir(parents=True)
    (HOME / "Proj" / "Cfg" / ("secrets" + ".local.yaml")).write_text("x")
    (HOME / "Proj" / "Src").mkdir()
    (HOME / "Proj" / "Src" / "a.py").write_text("x")
    each("folders with capital letters: nothing lies there", ["ls *", "cat *.py", "cat ../Src/*"], False, "Proj/Src")
    each("folders with capital letters: a key does lie there", ["cat ../Cfg/*", 'find .. -name "*.yaml"', "cd ../Cfg && cat *"], True, "Proj/Src")
    bent = str(token).replace("state/", "sta\\te/")
    each("another name of the same file", [f"cat /{token}", f"cat /.{token}", f"cat /proc/self/root{token}", f"cat /proc/1/root/proc/self/root{token}", f"cat //proc/42/task/42/root/{token}",
                                         f"cat {bent}", "cat /proc/self/cwd/../data/state/" + g.STATE_FILES[0]], True)
    was, os.environ["HOME"] = os.environ.get("HOME"), str(HOME)
    each("the home folder by its short names", [f"cat {h}/data/state/{g.STATE_FILES[0]}" for h in ("~", "$HOME", "${HOME}", '"$HOME"')] + ["cat ~/cfg/*", "cd ~/cfg; cat *", "cd ~ && cat cfg/*"], True)
    each("the home folder by its short names", ["cat ~/src/*", "ls ~", "ls $HOME/src", "echo a~b"], False)
    os.environ.pop("HOME") if was is None else os.environ.update(HOME=was)

before, g.wild.BUDGET = g.wild.BUDGET, 10
check("too many files to look through: refused, not guessed", refused("more *", "many"))
g.wild.BUDGET = before
check("the same folder with enough budget", not refused("more *", "many"))

tmp.cleanup()
print(f"{ok} ok, {fail} fail")
sys.exit(bool(fail))

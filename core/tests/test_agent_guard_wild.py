"""Шаблони з зірочкою в запобіжнику агентів (AH-304): вирок за тим, що справді лежить у теці, а не за самою зірочкою."""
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
each("unknown folder", ["cd $X && more *", "more $X/*", 'find $X -name "*.yaml"', "more ~/*"], True)
check("no working folder at all", g.blocked({"command": "more *"}, str(STATE), "", "Bash"))
each("the pattern names a key itself, the file need not exist", ["more secrets.loc*", "more nowhere/mozok_upd*"], True)
check("a search tool's file pattern works at every depth", g.blocked({"pattern": "x", "path": str(HOME), "glob": "*.yaml"}, str(STATE), str(HOME / "src")))
check("and is free where no key lies", not g.blocked({"pattern": "x", "glob": "*.yaml"}, str(STATE), str(HOME / "src")))

link = HOME / "side"
if sys.platform == "win32":
    import _winapi
    _winapi.CreateJunction(str(STATE), str(link))
else:
    link.symlink_to(STATE)
each("the state folder under another name", ["more side/*", "more ../home/side/*.json"], True, "")
short = HOME / "LONGNA~1"
short.mkdir()
(short / "a.txt").write_text("x")
check("a short Windows name is an ordinary folder", not refused("ls *", "LONGNA~1") and refused("more ~/*"))

before, g.wild.BUDGET = g.wild.BUDGET, 10
check("too many files to look through: refused, not guessed", refused("more *", "many"))
g.wild.BUDGET = before
check("the same folder with enough budget", not refused("more *", "many"))

tmp.cleanup()
print(f"{ok} ok, {fail} fail")
sys.exit(bool(fail))

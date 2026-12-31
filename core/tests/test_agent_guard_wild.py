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
# Запис оболонки, якого простий розбір не розуміє, винятком не стає (другий прохід рецензента)
each("the change of folder may fail or not apply", [f"cd src && true & {MORE} cfg/*", f'cd "src." && true; {MORE} cfg/*', f'cd "src " && {MORE} cfg/*', f"cd src:x && {MORE} cfg/*", f"cd '\"src\"' && {MORE} cfg/*",
                                                    f"cd src || {MORE} cfg/*", f"cd src && ls; {MORE} cfg/*", f"cd src &&& {MORE} cfg/*"], True, "")
each("names that go further than the screen", ["echo x > *.yaml", "ls * > l; xargs -a l cat", "git add * && git diff --cached", "git add -p *", "git status -v *", "ls * | cat", f"ls * && {MORE} *"], True, "cfg")
each("the way up written differently", [f"{MORE} .{{./cfg/*,x}}", f"{MORE} {{.,x}}{{./cfg/*,y}}", f"{MORE} .\\\n./cfg/*", f"{MORE} .\u201a\u201a./cfg/*", f"{MORE} .\u201b\u201b./cfg/*", f"{MORE} .\u201e\u201e./cfg/*",
                                        f"{MORE} .*/cfg/*", f"{MORE} .?/cfg/*", f"{MORE} .[.]/cfg/*", "gc (Join-Path (Split-Path (pwd)) cfg\\*)", "gc env:X\\*", "pwd | xargs dirname | xargs -I{} find {} -name '*.yaml'",
                                        f"{MORE} \u2024\u2024/cfg/*", f"{MORE} *\n{MORE} ../cfg/*", f"{MORE} * # x"], True)
# Третій прохід: межі слів, які оболонка бачить інакше, і програми, що виконують переданий їм текст
each("a second line behind a redirection", [f"ls *\n2>&1 {MORE} *", f"ls *\n2>/dev/null {MORE} *", f"ls *\r{MORE} *"], True, "cfg")
each("quotes read differently", [f'echo "\\" "; {MORE} *; echo " "\\"', f"echo 'x\u2019; gc *; echo \u2018y'", 'echo "x\u201d; gc *; echo \u201cy"', "echo 'x & type * & rem '", "echo 'x|type,*'", "echo 'x | type * '", "echo '\"' \"x & type *\"", "echo '^\"' '\"' \"x & type *\""], True, "cfg")
each("quotes read differently, the way out", [f'{MORE} * "x\\" "; {MORE} .\\./cfg/*; echo " "x\\"', f'{MORE} * "x\\" "; cd; {MORE} *; echo " "x\\"', 'gc -Path "x\u201d, (Join-Path (Split-Path (pwd)) cfg/*), \u201cy" -ea 0'], True)
each("a program that runs the text it is given", [f"find . -maxdepth 0 -exec sh -c 'cd; {MORE} *' {{}} +", f"find . -exec sh -c '{MORE} .\"\"./cfg/*' {{}} +", f'find . -exec {MORE} ".\\./cfg/*" {{}} +', f'git -c "alias.x=!{MORE} .\\./cfg/*" x', f"git grep -O'{MORE} x' x *",
                                                  f"sed '1e {MORE} x' *", f"awk 'BEGIN{{system(\"{MORE} x\")}}' *", f"rg --pre {MORE} x *", f"npx -c '{MORE} x' *", "sort --compress-program=sh *", "less '+!sh' *", "gh alias set x *"], True)
each("a search pattern is not a path", ["grep -n '\\bfoo\\b' *", "grep -nE '^\\s*def ' *", "grep -n '\\.py' *", "grep -rn '/api/' *", "grep -rn 'http://x' *", "grep -n '$x' *", "grep -rn --include='*.py' '100%' *", "rg -n '/api/' *",
                                         "grep -E 'a|b' *", "find . -name '*' -exec grep -l x {} \\;", "ls *;", "cd ./deep && grep x *", "wc -l * | sort -n | cut -c1-9"], False)
each("…unless it may be one", ["grep -f '../cfg/x' *", "grep -n x '../cfg/*'", "grep -e x '../cfg/*'", "rg --files '../cfg/*'", "rg -r '../cfg/*' x *", "grep -A 3 x '../cfg/*'", "grep '../cfg/*' -e x", "grep ../cfg/* x"], True)
NOTE = "git add a && git commit -m \"$(cat <<'EOF'\n%s\nEOF\n)\""
each("a commit message with a list", [NOTE % "Title\n\n* one: it's \"quoted\" $x `y`\n* two", (NOTE % "* one") + " && git status", "gh pr create --title x --body \"$(cat <<'EOF'\n* one\nEOF\n)\""], False, "")
each("…but nothing hides in it", [NOTE % f"x\nEOF\n)\"; {MORE} *; echo \"$(cat <<'EOF'\n* y", (NOTE % "* one") + f"; {MORE} *", (NOTE % "* one") + " *", f"{MORE} -m \"$(cat <<'EOF'\n*\nEOF\n)\"", (NOTE % "* one").replace("'EOF'", "EOF"),
                                  NOTE % f"* {(STATE / TOKEN).as_posix()}"], True, "")
INNER = "git commit -m 'a -m \"$(cat <<'EOF'\n'; %s; echo '\nEOF\n)\" '"
for where, what in (("cfg", f"{MORE} *"), ("", f"{MORE} cfg/*"), ("src", f"{MORE} ../cfg/*")):
    each("a message inside other quotes is not a message", [INNER % what], True, where)
each("…also after going to a folder", ["cd src && " + INNER % f"{MORE} ../cfg/*"], True, "")
each("find gives the files of the folder to a program", [f"find . -type f -exec {MORE} {{}} \\;", f"find . -type f -exec {MORE} {{}} + | head -50", "find . -type f -exec grep -h x {} +"], True, "")
each("…and in the folder of a key", [f"find . -type f -exec {MORE} {{}} +"], True, "cfg")
each("a pattern with quotes inside, objects that know their parent", ["grep -h 'x \"d ../cfg/* b\" c' a.py", "grep -rh 'x \"d ../cfg b\" c' *", "gci * | Select-Object -ExpandProperty Directory | gci -Recurse -File | gc", "git push --receive-pack='sh x' *", "git push --e='sh x' . HEAD:x ; grep x *", "git push --r='sh x' . ; grep x *"], True)
each("two messages and a push", [(NOTE % "* one") + " && " + (NOTE % "* two") + " && git push", (NOTE % "* one") + " && git push -u origin main"], False, "")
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
for name, bad in (("many lines", "\n" * 40000 + "*"), ("many cd", "cd x;" * 8000 + "*"), ("many words", " ".join(f"q{i}*z" for i in range(20000))), ("long word", "a" * 60000 + "*"), ("many quotes", "\"' " * 15000 + "*")):
    began = time.monotonic()
    check(f"{name}: refused", refused(f"{bad} {MORE} ../cfg/*"))
    check(f"{name}: in time ({time.monotonic() - began:.1f} s)", time.monotonic() - began < 3)
slow = g.wild.Look(str(STATE), g.ANY_FILES)
slow._walk = lambda top, until: time.sleep(1.6) or True
check("a slow look through a folder leaves time for the next check", all(not g.blocked({"command": c}, str(STATE), str(HOME / "src"), "Bash", slow) for c in ("grep x ./*", "grep x ./*", "dir")))
before, g.wild.LOOK = g.wild.LOOK, -1
check("no time to look through the folder: refused, not guessed", refused(f"{MORE} *", "many"))
g.wild.LOOK = before
check("the same folder with enough time", not refused(f"{MORE} *", "many"))

tmp.cleanup()
print(f"{ok} ok, {fail} fail")
sys.exit(bool(fail))

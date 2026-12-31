"""AH-321: у команді завдання код відрізняємо від даних за місцем, а не лише за назвою."""
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import command_code as C

ok = fail = 0
def check(name, cond, detail=""):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name, detail)
def code(line):
    words = line.split(); got, _ = C.named(words); return [words[k] for k in sorted(got) if k < len(words)]
J, D = "/srv/job", "/open/data"
for line in (f"/bin/bash {J} {D}", f"/bin/bash -e {J} {D}", f"/bin/sh -eu {J}", f"bash -o pipefail {J}", f"bash --rcfile x {J}", f"python3 {J} {D}", f"python3 -O {J} {D}", f"python3 -I {J} {D}",
             f"python3.13 -X utf8 {J}", f"env A=/x/y python3 -X utf8 {J} {D}", f"/usr/bin/env -S bash -e {J}", f"nice -n 5 bash {J} {D}", f"nice timeout 5 bash {J}", f"flock {D} bash {J}", f"timeout 5 {J} {D}",
             f"node -r x {J} {D}", f"bun run {J} {D}", f"deno run -A {J}", f"php {J}", f"pwsh -File {J}", f"bash -- {J} {D}", f"perl -w {J}"):
    check("the script is found: " + line, J in code(line) and D not in code(line), code(line))
for line in ("", "bash", "python3 -X", "env", "flock", f"cp /open/node {D}", f"python3 -m json.tool {D}", f"python3 -c x {D}", f"bash -c x {D}", f"bash -ec x {D}", f"perl -e x {D}", f"node -e x {D}", f"echo bash {D}", f"flock {D}"):
    check("nothing but data: " + line, not [w for w in code(line) if w.startswith("/")], code(line))
check("a module loaded first is code too", "/srv/x" in code(f"node -r /srv/x {J}") and J in code(f"node -r /srv/x {J}"))
long = "import os; " + "x/" * 4000
check("the text of a program is not a path", C.programs([{"command": ["python3", "-c", long], "cwd": "/ok"}]) == ["/ok"], "")
check("a too long word is not a path either", C.programs([{"command": ["echo", "/" + "x" * 9000]}]) == [])
check("a value inside an option", C.programs([{"command": ["node", "--require=/srv/a/x.js", "-v"]}]) == ["/srv/a"], C.programs([{"command": ["node", "--require=/srv/a/x.js", "-v"]}]))
check("odd commands do no harm", C.programs([{"command": None}, {"native": None}, {"command": [], "cwd": 5}, {"command": [5, None]}]) == [])
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

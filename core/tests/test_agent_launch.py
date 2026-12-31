"""AH-321: процес агента через службу — той самий Popen для ядра, чужих змінних не передано, з ядром зникає й процес.
Тут обидві сторони — один користувач (межу між двома перевіряє tests/linux/agent_boundary.py зі справжніми службами)."""
import json, os, pathlib, socket, subprocess, sys, tempfile, threading, time
import _env  # noqa: F401 — ізольована тека даних

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)
def err(fn, *a, **k):
    try: fn(*a, **k)
    except (OSError, ValueError, subprocess.SubprocessError) as e: return str(e) or type(e).__name__
def settle(cond, t=8.0):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.02)
    return cond()

if os.name == "nt":
    print("0 ok, 0 fail (лише Linux)"); raise SystemExit(0)

from aihome_cc import os_process
from aihome_cc.agent_place import launch, launcher, wire
tmp = pathlib.Path(tempfile.mkdtemp()); path = str(tmp / "launch.sock")
fake = tmp / "claude"; fake.write_text("#!/bin/sh\necho \"claude $1\"\n"); fake.chmod(0o755)
os.environ["CORE_SECRET_CANARY"] = "x"; os.environ["LISTEN_FDS"] = "1"
said = []
def serve(uid, where):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(where); s.listen(16)
    L = launcher.Launcher(uid, said.append, {"claude": lambda: str(fake), "codex": lambda: None}, str(tmp))
    threading.Thread(target=L.serve, args=(s,), daemon=True).start()
    return L
serve(os.getuid(), path)
A = launch.AgentLauncher(path); PY = sys.executable

# ---- звичайний процес ----
p = A.popen([PY, "-u", "-c", "import sys\nfor l in sys.stdin: print('<'+l.strip()+'>'); sys.stderr.write('e\\n')"])
p.stdin.write("привіт\n"); p.stdin.flush(); it = iter(p.stdout)
check("lines go both ways while it runs", next(it) == "<привіт>\n" and p.poll() is None and os_process.alive(p.pid))
p.stdin.write("б" * 3_000_000 + "\n"); p.stdin.flush(); check("a long line passes whole", len(next(it)) == 3_000_003)
p.stdin.close(); check("the end of the input ends it, the code comes back", p.wait(8) == 0 and p.poll() == 0 and list(p.stderr) == ["e\n"] * 2)
check("the exit code is the real one", A.run([PY, "-c", "import sys; print('a'); sys.stderr.write('b'); sys.exit(7)"], "", 10) == (7, "a\n", "b"))
check("the data reaches it", A.run([PY, "-c", "import sys; print(len(sys.stdin.read()))"], "я" * 200_000, 10)[1] == "200000\n")

# ---- що служба запускає ----
check("claude is found by the service, not by the core", A.run(["claude", "hi"], "", 10)[1] == "claude hi\n")
check("what is not installed is said so", "не встановлено" in (err(A.popen, ["codex"]) or ""))
check("a name without a path is refused", err(A.popen, ["sh", "-c", "true"]) and err(A.popen, []) and err(A.popen, ["/no/such/file"]))
check("a folder that is not there is refused", "немає" in (err(A.popen, ["/bin/true"], "/no/such/folder") or "") and err(A.popen, ["/bin/true"], "relative"))
check("without a folder it starts at home", A.run(["/bin/pwd"], "", 10)[1].strip() == os.path.realpath(tmp))

# ---- оточення ----
env = json.loads(A.run([PY, "-c", "import os, json; print(json.dumps(dict(os.environ)))"], "", 10, env={"MOZOK_AGENT": "Ч"})[1])
check("only the listed variables are passed", env.get("MOZOK_AGENT") == "Ч" and "LISTEN_FDS" not in env)
check("the core refuses to send anything else", err(A.popen, ["/bin/true"], "", {"PATH": "/x"}) and err(A.popen, ["/bin/true"], "", dict(os.environ)))
raw = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); raw.connect(path); wire.send(raw, {"argv": ["/bin/true"], "env": {"LD_PRELOAD": "/x"}})
check("and the service refuses to take it", "передавати" in wire.receive(raw)[0].get("error", "")); raw.close()

# ---- кінець ----
tree = "import subprocess, sys, time\nc = subprocess.Popen(['/bin/sleep', '60'])\nprint(c.pid, flush=True)\ntime.sleep(60)"
p = A.popen([PY, "-c", tree]); child = int(next(iter(p.stdout))); p.kill()
check("kill stops it with its children", p.wait(8) == -9 and settle(lambda: not os_process.alive(child)))
p = A.popen([PY, "-c", tree]); child = int(next(iter(p.stdout))); p._sock.shutdown(socket.SHUT_RDWR)
check("the core is gone: so is the process", settle(lambda: not os_process.alive(child) and not os_process.alive(p.pid)))
t0 = time.time(); e = err(A.run, [PY, "-c", tree], "", 1.0); check("a time limit holds", "timed out" in e and time.time() - t0 < 5)
real, launch.MAX_OUTPUT = launch.MAX_OUTPUT, 1000
r = A.run([PY, "-c", "import time\nwhile True: print('x' * 100, flush=True)"], "", 10); check("endless output is cut", len(r[1]) == 1000 and r[0] != 0); launch.MAX_OUTPUT = real
real, launch.MAX_LINE = launch.MAX_LINE, 1000
p = A.popen([PY, "-c", "import time\nprint('x' * 5000, flush=True); time.sleep(60)"]); check("an endless line ends the process, not the core", list(p.stdout) == [] and p.wait(8) == -9); launch.MAX_LINE = real
fds = len(os.listdir("/proc/self/fd"))
for _ in range(20): A.run(["/bin/true"], "", 10)
check("nothing is left open", settle(lambda: len(os.listdir("/proc/self/fd")) <= fds + 2))

# ---- чужий і ворожий ----
serve(os.getuid() + 1, str(tmp / "other.sock")); check("another user is not served", isinstance(err(launch.AgentLauncher(str(tmp / "other.sock")).popen, ["/bin/true"]), str) and any("чужий" in x for x in said))
check("no service is a plain error", "не відповідає" in err(launch.AgentLauncher(str(tmp / "none.sock")).popen, ["/bin/true"]))
def hostile(reply, files=0):
    where = str(tmp / f"h{time.time_ns()}.sock"); s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(where); s.listen(1)
    def one():
        c, _ = s.accept(); wire.receive(c); f = [os.open("/etc/hostname", os.O_RDONLY) for _ in range(files)]
        try:
            c.sendall(reply) if isinstance(reply, bytes) else wire.send(c, reply, f)
        except OSError: pass
        time.sleep(0.2); c.close()
        for x in f: os.close(x)
    threading.Thread(target=one, daemon=True).start()
    return err(launch.AgentLauncher(where).popen, ["/bin/true"])
check("nonsense from the service is refused", all(hostile(*x) for x in (({"pid": 1},), ({"pid": 1}, 3), ({"pid": 1}, 5), ({"pid": "1"}, 3), (b"\xff\xff\xff\xff",), (b"\0\0\0\2[]",), (b"\0\0\0\3xyz",), (b"",), ({"error": "x" * 9000},))))
check("a long error is cut", len(hostile({"error": "x" * 9000})) <= 500)
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

"""AH-316: ядро на Windows і Linux — процеси, навантаження, замок запису, псевдотермінал, шлюз, пошук браузера.
Розбір текстів системи перевіряється всюди, справжні виклики — на тій системі, де йде набір."""
import os, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import backup_records as br, backup_run, default_gateway as gw, machine, os_process as op, paths, pseudo_terminal, sole_writer

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def until(cond, t=10.0):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.05)
    return bool(cond())
NT = os.name == "nt"; tmp = pathlib.Path(tempfile.mkdtemp())

# ---- процеси ----
mark = f"mozok-mark-{os.getpid()}"
p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", mark], creationflags=op.NO_WINDOW)
check("a running process is found by its command line", any(pid == p.pid and mark in cmd for pid, cmd in op.list_processes()) and op.alive(p.pid) and op.alive(os.getpid()))
p.kill()
if not NT: check("a finished process nobody has collected yet is not alive", until(lambda: not op.alive(p.pid)) and all(pid != p.pid for pid, _ in op.list_processes()))
p.wait(); check("a finished process is not alive", not op.alive(p.pid) and not op.alive(0) and not op.alive(-1) and not op.alive(2 ** 40 if not NT else 2 ** 31 - 4))
check("a hook command runs as the CLI would run it", subprocess.run(op.command_line(f'"{sys.executable}" -c "raise SystemExit(7)"')).returncode == 7)
if not NT:
    keep = os.environ.get("SHELL"); os.environ["SHELL"] = "/usr/sbin/nologin"
    check("a service user without a shell still gets a terminal", os.path.basename(op.login_shell()) in ("bash", "sh")); os.environ["SHELL"] = keep or "/bin/sh"
src = "\n".join(f.read_text(encoding="utf-8") for f in (_env.CORE / "aihome_cc").rglob("*.py") if f.name not in ("os_process.py", "ha_ops.py"))
check("no module sets the Windows flag by itself", "0x08000000" not in src and "CREATE_NO_WINDOW\", 0)" not in src)

# ---- навантаження ----
check("CPU of Linux: waiting for the disk is idle, guests are not counted twice", machine.cpu_of("cpu  100 5 50 800 40 1 4 0 77 0\ncpu0 1 2 3 4") == (840, 1000))
check("memory of Linux: file cache is not 'used'", machine.mem_of("MemTotal:       16000000 kB\nMemFree:          500000 kB\nMemAvailable:   12000000 kB\nHugePages_Total:       0\n") == (25.0, 16000000 * 1024))
one, c = machine.machine_sample(); time.sleep(0.3); two, _ = machine.machine_sample(c)
check("the real sample is complete", 0 < one["mem"] <= 100 and one["mem_total"] > 10 ** 8 and one["disk_free"] > 0 and one["cpu"] is None and 0 <= two["cpu"] <= 100)

# ---- один писар ----
name = f"MozokTest{os.getpid()}"; held = sole_writer.take(name)
other = lambda: subprocess.run([sys.executable, "-c", f"from aihome_cc import sole_writer as s; raise SystemExit(0 if s.take({name!r}) else 5)"], cwd=str(_env.CORE), creationflags=op.NO_WINDOW).returncode      # noqa: E731
check("a second writer is refused while the first one works", held is not None and other() == 5)
q = subprocess.Popen([sys.executable, "-c", f"from aihome_cc import sole_writer as s; import time; h = s.take('{name}b'); print('up', flush=True); time.sleep(60)"], cwd=str(_env.CORE), stdout=subprocess.PIPE, creationflags=op.NO_WINDOW)
q.stdout.readline(); check("the lock is held by the other process", sole_writer.take(name + "b") is None)
q.kill(); q.wait(); q.stdout.close(); got = []
def freed():
    if not got and (lock := sole_writer.take(name + "b")) is not None: got.append(lock)
    return bool(got)
check("a writer that was killed leaves no lock behind", until(freed))

# ---- псевдотермінал ----
def talk(code, say=None, size=(24, 80)):
    t = pseudo_terminal.spawn([sys.executable, "-X", "utf8", "-u", "-c", code], str(tmp), dict(os.environ, TERM="xterm"), *size); out = ""
    if say: t.write(say)
    while True:
        try: out += t.read(4096)
        except EOFError: break
    until(lambda: not t.isalive()); return out, pseudo_terminal.exit_code(t)
out, code = talk("import os,sys; s=os.get_terminal_size(); print(s.lines, s.columns, sys.stdin.isatty(), 'привіт ' + input()); sys.exit(3)", "світе\r", (31, 101))
check("size, input, Ukrainian text and the exit code", "31 101 True" in out and "привіт світе" in out and code == 3 or print("  ", repr(out), code))
if not NT:
    out, code = talk("import os,time,signal; os.write(1, b'a\\xff'); time.sleep(.2); os.write(1, b'\\xd0'); time.sleep(.3); os.write(1, b'\\x96z'); time.sleep(.2); os.kill(os.getpid(), signal.SIGTERM)")
    check("a broken byte and a letter cut in half do not end the session; a signal is a negative code", "a\ufffd" in out and "Жz" in out and code == -15 or print("  ", repr(out), code))

# ---- шлюз ----
ROUTE = "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\nwlan0\t00000000\t0100000A\t0003\t0\t0\t600\t00000000\t0\t0\t0\neth0\t00000000\t0132A8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0\neth0\t0032A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0\n"
check("gateways of Linux: the cheaper route first", sys.byteorder != "little" or gw.of_proc_route(ROUTE) == ["192.168.50.1", "10.0.0.1"])
check("gateways of Windows", gw.of_route_print("  0.0.0.0          0.0.0.0     192.168.50.1    192.168.50.20     25\n") == ["192.168.50.1"])
check("this computer answers with addresses or nothing", all(re.fullmatch(r"[\d.]+", x) for x in gw.gateways()))

# ---- дзеркало без robocopy (працює й у Windows, тож перевіряється всюди) ----
from aihome_cc import mirror_copy as mc
A, B = tmp / "джерело", tmp / "копія"; EX = br.Excludes(["target"], ["*.log"])
def put(rel, text="x", root=A): f = root / rel; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(text, encoding="utf-8"); return f
def sync(): pl = mc.plan(str(A), str(B), EX); return pl.bytes, mc.apply(str(A), str(B), EX, pl)
tree = lambda root: {f.relative_to(root).as_posix(): f.read_text(encoding="utf-8") if f.is_file() else None for f in root.rglob("*")}      # noqa: E731
put("a.txt", "one"); put("глибоко/ще/b.txt", "two"); put("target/x"); put("run.log"); (A / "порожня").mkdir()
WANT = {"a.txt": "one", "глибоко": None, "глибоко/ще": None, "глибоко/ще/b.txt": "two", "порожня": None}
check("mirror: everything except the exclusions, then nothing more to do", sync() == (6, []) and tree(B) == WANT and sync() == (0, []))
put("target/old", "keep", B); put("чуже/c.txt", "z", B); put("run.log", "keep", B)
check("mirror: extra files go, what lies under an excluded name stays", sync() == (0, []) and tree(B) == {**WANT, "target": None, "target/old": "keep", "run.log": "keep"})
plain = lambda root: {k: v for k, v in tree(root).items() if not k.startswith("target") and not k.endswith(".log")}      # noqa: E731
put("a.txt", "three"); shutil.rmtree(A / "порожня"); put("порожня", "now a file"); (A / "глибоко/ще/b.txt").unlink(); put("глибоко/ще/b.txt/c", "now a folder")
check("mirror: a change, a file in place of a folder and the other way round", sync()[1] == [] and plain(A) == plain(B) and tree(B)["a.txt"] == "three" and tree(B)["порожня"] == "now a file")
# Файл змінився, поки його копіювали: наступний запуск має це побачити
(A / "live").write_text("one1"); time.sleep(0.05); real_copy = shutil.copyfile
def late(a, b, **k):
    real_copy(a, b, **k)
    if str(a).endswith("live"): pathlib.Path(a).write_text("two2")
shutil.copyfile = late; sync(); shutil.copyfile = real_copy; time.sleep(0.05)
check("mirror: a file rewritten while it was being copied is copied again", (B / "live").read_text() == "one1" and sync()[1] == [] and (B / "live").read_text() == "two2")
(A / "live").write_text("tri3"); check("mirror: ...and one rewritten a moment later, with the same size", sync()[1] == [] and (B / "live").read_text() == "tri3")
(A / "gone").write_text("x"); p_ = mc.plan(str(A), str(B), EX); (A / "gone").unlink()
check("mirror: a temporary file deleted before its turn is not a failure", mc.apply(str(A), str(B), EX, p_) == [] and not (B / "gone").exists())
p_ = mc.plan(str(A), str(B), EX); was_, now_ = mc._which, []
def swapped(p): now_.append(p); return was_(p) if len(now_) < 2 else (0, 0)
mc._which = swapped; kept = tree(B); said = mc.apply(str(A), str(B), EX, mc.plan(str(A), str(B), EX)); mc._which = was_
check("mirror: the source was unmounted meanwhile — nothing is deleted, the run is a failure", said == ["не прочитано: ."] and tree(B) == kept)
(A / "live").unlink(); long_ = "д" * 125; (A / long_).write_text("x"); check("mirror: a name of the greatest length", sync()[1] == [] and (B / long_).exists()); (A / long_).unlink(); sync()
real_scan, before = os.scandir, tree(B)
def blind(p):
    if str(p).endswith("глибоко"): raise PermissionError(13, "no")
    return real_scan(p)
mc.os = type("Os", (), {**{k: getattr(os, k) for k in dir(os) if not k.startswith("__")}, "scandir": staticmethod(blind)}); (A / "a.txt").unlink(); said = sync()[1]; mc.os = os
check("mirror: a folder that cannot be read stops every deletion and is reported", len(said) == 1 and "глибоко" in said[0] and tree(B) == before)
check("mirror: the next run catches up", sync()[1] == [] and "a.txt" not in tree(B))
check("mirror: back from the copy — a folder and one file", mc.back(str(B), str(tmp / "назад")) == [] and tree(tmp / "назад") == tree(B) and mc.back(str(B / "порожня"), str(tmp / "один" / "f")) == [] and (tmp / "один" / "f").read_text(encoding="utf-8") == "now a file" and mc.back(str(B / "нема"), str(tmp / "q")) != [])
if not NT:
    (A / "link").symlink_to("/etc"); os.mkfifo(A / "pipe"); (B / "way out").symlink_to(tmp / "назад"); (B / "порожня").unlink(); (B / "порожня").symlink_to(tmp / "один" / "f")
    check("mirror: links are neither copied nor followed out of the copy", sync()[1] == [] and not (B / "link").exists() and not (B / "pipe").exists() and not os.path.lexists(B / "way out") and (tmp / "назад" / "порожня").exists()
          and not (B / "порожня").is_symlink() and (tmp / "один" / "f").read_text(encoding="utf-8") == "now a file")

    os.chmod(A / "глибоко", 0o500); os.chmod(A, 0o700); os.chmod(B, 0o755); sync()
    check("mirror: rights of folders, the copy stays writable for the next run", (B / "глибоко").stat().st_mode & 0o777 == 0o700 == B.stat().st_mode & 0o777)
    fds = lambda: len(os.listdir("/proc/self/fd"))      # noqa: E731
    fd0, th0 = fds(), threading.active_count()
    for _ in range(4):
        t_ = pseudo_terminal.spawn(["cat"], None, dict(os.environ), 24, 80); t_.write("\ud83d"); t_.write("after\n"); got_ = ""
        while "after" not in got_: got_ += t_.read()
        t_.terminate(force=True); pseudo_terminal.done(t_)
    check("a terminal survives half an emoji and leaves neither a thread nor a descriptor", until(lambda: fds() <= fd0 and threading.active_count() <= th0))

# ---- канал колектора ----
from aihome_cc import collector_proc as cp, paths, startup
import socket, threading, types
paths.STATE.mkdir(parents=True, exist_ok=True); (paths.STATE / "api_token").write_text("t" * 40)
if not NT: pathlib.Path(cp.address()).write_text("left by a dead process")
ear = cp.listen(); threading.Thread(target=cp.Child.serve, args=(types.SimpleNamespace(handle=lambda r: {"ok": True, "op": r["op"]}, log=None), ear), daemon=True).start()
check("the collector's channel carries a request and its answer", cp.call({"op": "status"}) == {"ok": True, "op": "status"})

# ---- порт після перезапуску ----
s1 = socket.create_server(("127.0.0.1", 0)); port = s1.getsockname()[1]; c1 = socket.create_connection(("127.0.0.1", port)); a1, _ = s1.accept()
check("a port someone listens on is not free", startup.who_holds("127.0.0.1", port, 0.3) == "other")
a1.close(); c1.close(); s1.close(); check("a port with connections just closed by the core is free again", startup.who_holds("127.0.0.1", port, 0.3) == "free")

# ---- служба чи лише згадка про неї ----
from aihome_cc.services import _runs
check("a service is a process that runs its script", all(_runs(c, "load_monitor.py", ["pythonw"]) for c in ('"C:\\Py\\pythonw.exe" C:\\w\\load_monitor.py', '/usr/bin/python3.13 -u /srv/load_monitor.py --x', '"C:\\Program Files\\py\\python.exe" "C:\\my dir\\load_monitor.py"', "/bin/sh /srv/load_monitor.py", 'cmd.exe /c "C:\\my dir\\load_monitor.py"')))
check("...also when it is a program of its own, or named without an ending", _runs("C:\\t\\frpc.exe -c x.toml", "frpc", ["frpc.exe"]) and _runs('pythonw "C:\\my dir\\load_monitor.py"', "load_monitor", ["pythonw"]) and _runs("/usr/bin/node /srv/index.js", "index.js", ["/srv/index.js"]))
check("...not an editor, a shell or an agent that mentions it", not any(_runs(c, "load_monitor.py", ["pythonw"]) for c in ("notepad.exe C:\\w\\load_monitor.py", 'claude.exe -p "fix load_monitor.py please"', "bash -c 'tail load_monitor.py'", 'python.exe -c "print(1) # load_monitor.py is fine"', "")))

# ---- копії ----
from aihome_cc import mount_point
check("a folder knows its mount; the same place is not lost, another is", mount_point.of(tmp) == ("" if NT else mount_point.of(tmp / "nowhere" / "deep")) and not mount_point.lost(tmp, mount_point.of(tmp)) and not mount_point.lost(tmp, None) and (NT or mount_point.lost(tmp, "/mnt/nas")))
if not NT:
    def refused(p):
        try: br.clean_dest({"path": p})
        except br.RecordError as e: return "/mnt/backup" in str(e)
    check("a folder of Linux is taken as it is", br.clean_dest({"path": "/mnt/Копії/дім/"})["path"] == "/mnt/Копії/дім" and br.clean_exclude(["/srv/x/", "*.tmp"]) == ["/srv/x", "*.tmp"])
    check("not a full path, or a way out of it", all(map(refused, ("backup", "C:\\x", "/mnt/../etc", "//nas/x", ""))))
    check("capital letters name another folder", not br.inside("/srv/Data/x", "/srv/data") and br.inside("/srv/data/x", "/srv/data") and br.inside("/x", "/") and not br.inside("/srv/data2", "/srv/data"))
    src_ = tmp / "src"; src_.mkdir(); (src_ / "a").write_text("x"); os.mkfifo(src_ / "pipe")
    check("a pipe in the folder does not stop the copy forever", [a for _, a, d in backup_run.walk(str(src_), br.Excludes([])) if not d] == ["src/a"])
print(f"{ok} ok, {fail} fail"); raise SystemExit(1 if fail else 0)

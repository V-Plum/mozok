"""AH-321: порт, який тримає systemd, ядро бере готовим; без systemd (і у Windows) усе, як було."""
import asyncio, os, socket, subprocess, sys
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import systemd_sockets as ss

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)
os.environ.update(LISTEN_FDS="2", LISTEN_PID="1")
check("sockets meant for another process are not ours", ss.received() == [] and ss.held(8787) == [] and ss.tcp_ports() == set())
check("the variables do not reach child processes", not {"LISTEN_FDS", "LISTEN_PID"} & set(os.environ))

a = socket.create_server(("127.0.0.1", 0)); u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.bind(("127.0.0.1", 0)); port = a.getsockname()[1]
ss._held = [a, u]
copy = ss.held(port); check("a held port gives a copy: closing it frees nothing", len(copy) == 1 and copy[0].getsockname()[1] == port and copy[0].close() is None and a.fileno() > 0)
check("the kind matters", ss.held(u.getsockname()[1]) == [] and len(ss.held(u.getsockname()[1], socket.SOCK_DGRAM)) == 1 and ss.tcp_ports() == {port})

async def parked():
    p = ss.Parked(); await p.only({port}); out = []
    r, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 5); out.append(await asyncio.wait_for(r.read(10), 5)); w.close()
    await p.only({port}); await p.only(set())
    server = await asyncio.start_server(lambda _r, w2: (w2.write(b"hi"), w2.close()), sock=ss.held(port)[0])
    r, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 5); out.append(await asyncio.wait_for(r.read(10), 5)); w.close(); server.close()
    return out
if os.name != "nt":                      # копію сокета цикл подій Windows удруге не прийме, та й systemd там немає
    check("a parked port lets everybody go; off the parking it serves", asyncio.run(parked()) == [b"", b"hi"])
    code = "import os\nos.environ['LISTEN_PID'] = str(os.getpid())\nfrom aihome_cc import systemd_sockets as s\nprint([x.getsockname()[1] for x in s.received()], os.get_inheritable(3))"
    r = subprocess.run([sys.executable, "-c", f"import os\nos.dup2({a.fileno()}, 3)\nos.environ.update(LISTEN_FDS='1')\nos.execv({sys.executable!r}, [{sys.executable!r}, '-c', {code!r}])"],
                       pass_fds=[a.fileno()], capture_output=True, text=True)
    check("handed over as systemd does it", r.stdout.strip() == f"[{port}] False")
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

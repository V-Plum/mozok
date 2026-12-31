"""AH-321: термінали в службі агентів і хост, що бреше. Один користувач; два — tests/linux/agent_boundary.py."""
import json, logging, math, os, pathlib, shutil, socket, subprocess, sys, tempfile, threading, time
import _env  # noqa: F401 — ізольована тека даних
tmp = pathlib.Path(tempfile.mkdtemp()); home = tmp / "home"
if os.name != "nt": os.environ.update(MOZOK_AGENT_SOCKET=str(tmp / "launch.sock"), MOZOK_AGENT_HOME=str(home), CORE_SECRET="canary-1")      # теку агентів agents.py читає під час імпорту
from aihome_cc.agent_place import terminals as T

ok = fail = 0
def check(name, cond, detail=""):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name, detail)
# ---- чужому хостові не віримо: лише знайомі поля знайомих видів (на будь-якій системі) ----
for bad in (None, [], "x", 5, {}, {"id": 5}, {"id": "../x"}, {"id": "a" * 60}): check(f"not a session: {bad}", T.clean_session(bad) is None)
s = T.clean_session({"id": "t1", "title": ["x"], "pid": "9", "alive": 1, "started": math.nan, "cols": 1e99, "meta": [], "command": "a\x1b[31m" + "b" * 999, "extra": "x"})
check("odd fields become empty", s["title"] == "" and s["pid"] is None and s["alive"] is False and s["started"] == 0 and s["cols"] == 0 and "\x1b" not in s["command"] and len(s["command"]) <= 80 and "extra" not in s, s)
st = T.clean_state({"model": ["x"], "context": {"pct": math.inf}, "subagents": {str(i): 5 for i in range(500)}, "tasks": "xx", "attention": {"text": 5}, "turns": "1", "working": "yes", "cost": 5})
check("odd state too", st["model"] is None and st["context"]["pct"] is None and len(st["subagents"]) == 50 and st["tasks"] == [] and st["attention"]["text"] == "" and st["working"] is False and json.dumps(st, allow_nan=False), st)
check("odd limits", T.clean_limits({"limits": [1]}) is None and T.clean_limits({"limits": {"a": {"used": True}, "b": 1}}) is None and T.clean_limits(None) is None)
if os.name == "nt":
    print(f"{ok} ok, {fail} fail"); raise SystemExit(1 if fail else 0)

from aihome_cc.agent_place import place as P
exe = home / ".local/bin/claude"; exe.parent.mkdir(parents=True)
shutil.copy(pathlib.Path(__file__).parent / "linux/fake_claude.py", exe); exe.chmod(0o755)
serve = """import os, socket, sys, threading
from aihome_cc.agent_place import service
from aihome_cc.agent_place.launcher import Launcher
def sock(name):
    s = socket.socket(socket.AF_UNIX); s.bind(os.path.join(sys.argv[1], name)); s.listen(16); return s
a, b = sock('launch.sock'), sock('host.sock')
threading.Thread(target=service.terminals, args=(b,), daemon=True).start()
Launcher(os.getuid()).serve(a)"""
env = {k: v for k, v in os.environ.items() if not k.startswith("MOZOK_") and k != "CORE_SECRET"} | {"HOME": str(home), "MOZOK_DATA": str(home / "mozok"), "PYTHONPATH": str(_env.CORE)}
service = subprocess.Popen([sys.executable, "-X", "utf8", "-c", serve, str(tmp)], env=env)
log = logging.getLogger("t"); log.disabled = True
state = tmp / "core"; state.mkdir()
sys.path.insert(0, str(pathlib.Path(__file__).parent / "linux"))
import place_terminal
from aihome_cc import skills
class Conf(dict):
    def set(self, k, v): self[k] = v
place = P.current(log)
kit = skills.AgentKit(Conf(), log, "http://127.0.0.1:8787", is_registered=lambda: False); kit.place = place
end = time.time() + 15
while time.time() < end and not place_terminal.registry(place, state, kit).host_info(): time.sleep(0.1)
def lying(reply: bytes):
    """Хост, що на все відповідає цими байтами."""
    d = pathlib.Path(tempfile.mkdtemp()); srv = socket.socket(socket.AF_UNIX); srv.bind(str(d / "host.sock")); srv.listen(8)
    def loop():
        while True:
            c, _ = srv.accept()
            try: c.recv(65536); c.sendall(reply)
            except OSError: pass
            c.close()
    threading.Thread(target=loop, daemon=True).start()
    q = place_terminal.registry(P.Place(log, str(d / "launch.sock"), str(home)), d, kit); q._tabs = [{"id": "t1", "provider": "shell", "title": "x", "cwd": "/", "session": "s", "created": 0}]; return q
http = lambda body, code=200: f"HTTP/1.1 {code} OK\r\nContent-Length: {len(body.encode())}\r\n\r\n{body}".encode()
try:
    for row in place_terminal.run(place, state, kit, ["canary-1"], os.getuid()): check(*row)
    for row in place_terminal.run(place, state, kit, [], os.getuid(), restarted=True): check(*row)
    # ---- запобіжник не працює або служба мовчить: Claude не запускаємо, вкладку не забуваємо ----
    real = place.ask
    def broken(do, **a):
        if do == "terminal": raise P.PlaceError("запобіжник ключів не працює")
        return real(do, **a)
    reg = place_terminal.registry(place, state, kit); place.ask = broken
    try: reg.open("claude", "X"); check("no guard, no session", False)
    except T.AgentError as e: check("no guard, no session", "запобіжник" in str(e) and not reg._tabs, e)
    place.ask = real
    bad = home / "mozok/state/agents/t9.json"; bad.write_text('{"effort": "\\ud800", "version": "2"}'); got = place.ask("terminal_states", tabs=["t9"]); check("half an emoji in a state file stops nobody", got["t9"]["version"] == "2", got); bad.unlink()
    reg = place_terminal.registry(place, state, kit); s = reg.open("shell", "S"); sock, place.launcher.path = place.launcher.path, "/no/such/launch.sock"
    try: reg.close(s["id"]); check("a tab is not forgotten while the service is silent", False)
    except T.AgentError: check("a tab is not forgotten while the service is silent", len(reg._tabs) == 1)
    place.launcher.path = sock; reg.close(s["id"]); check("and closes when it is back", not reg._tabs and reg._call("/sessions")["sessions"] == [])
    d = pathlib.Path(tempfile.mkdtemp()); srv = socket.socket(socket.AF_UNIX); srv.bind(str(d / "host.sock")); srv.listen(8)
    def drip():
        c, _ = srv.accept()
        try:
            for b in b"HTTP/1.1 200 OK\r\nContent-Length: 900\r\n\r\n" + b" " * 900: c.sendall(bytes([b])); time.sleep(0.2)
        except OSError: pass
    threading.Thread(target=drip, daemon=True).start(); t0 = time.time()
    check("a reply byte by byte is cut", place_terminal.registry(P.Place(log, str(d / "launch.sock"), str(home)), d, kit).host_info() is None and time.time() - t0 < 4, time.time() - t0)
    for reply in (b"", b"garbage\r\n\r\n", http("[]"), http("{}"), http('{"version": "1"}'), http('{"version": 99}'), http("[" * 200000), http('"' + "x" * 2_000_000 + '"'), http('{"error": {"a": 1}}', 500)):
        q = lying(reply); d = q.describe()
        check(f"a host saying {reply[:60]} is no host", d["host"]["ok"] is False and q.restore_after_host_start() == 0)
        try: q._start(q._tabs[0], False); check("nothing starts", False)
        except T.AgentError as e: check("and the words are ours", "{" not in str(e), e)
    q = lying(http('{"version": 1, "started": 5, "sessions": [{"id": "jarvis", "alive": true}, {"id": "t1", "alive": true, "title": 5}, 7]}'))
    d = q.describe(); check("it cannot pass a session off as the assistant", [x["id"] for x in d["sessions"]] == ["t1"] and d["jarvis"]["in_host"] is False and d["sessions"][0]["title"] == "x", d["sessions"])
finally:
    service.kill()
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

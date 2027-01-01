"""Тести хоста терміналів і реєстру агентів: справжній хост на тестовому порту, сесії — cmd/python."""
import sys, os, json, time, logging, pathlib, tempfile, subprocess, uuid
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agents as ag, ptyhost
from aihome_cc.os_process import NO_WINDOW, list_processes
from websockets.sync.client import connect

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

def settle(cond, t=20.0):
    end = time.time() + t
    while not cond() and time.time() < end: time.sleep(0.05)

def ended(sid, t=30.0):
    """Дочекатись, доки хост побачить кінець сесії: на завантаженій машині це не мить."""
    end = time.time() + t
    while time.time() < end and any(x["id"] == sid and x["alive"] for x in reg._call("/sessions")["sessions"]): time.sleep(0.1)

import socket
with socket.socket() as _s: _s.bind(("127.0.0.1", 0)); PORT = _s.getsockname()[1]      # вільний: набір можуть ганяти одразу кілька сесій
NT = os.name == "nt"
SHOW = 'cmd.exe /k "echo custom-ok"' if NT else "sh -c 'echo custom-ok; exec sh'"
NOWHERE = r"C:\нема-такої" if NT else "/нема/такої"
tmp = pathlib.Path(tempfile.mkdtemp())
log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
host = subprocess.Popen([sys.executable, "-m", "aihome_cc.ptyhost", str(PORT)], cwd=str(_env.CORE),
                        creationflags=NO_WINDOW)
try:
    reg = ag.AgentRegistry(log, PORT, tmp / "tabs.json", spawn_host=False, status_dir=tmp / "st")
    settle(reg.host_info, 40)
    info = reg.host_info(); check("host up", bool(info) and info["version"] == 1)
    tok = reg._token()
    import urllib.request, urllib.error
    try: urllib.request.urlopen(f"http://127.0.0.1:{PORT}/sessions", timeout=3); check("no token → 401", False)
    except urllib.error.HTTPError as e: check("no token → 401", e.code == 401)
    # вкладка PowerShell
    s = reg.open("shell", "Тест  оболонки", str(tmp))
    check("open", s["alive"] and s["title"] == "Тест оболонки" and s["pid"])
    tid = s["id"]
    check("tab saved", json.loads((tmp / "tabs.json").read_text(encoding="utf-8"))[0]["id"] == tid)
    ws = connect(f"ws://127.0.0.1:{PORT}/sessions/{tid}/io?token={tok}")
    head = json.loads(ws.recv()); check("ws header", head["t"] == "h" and head["alive"])
    ws.send(json.dumps({"t": "i", "d": "echo MOZOK-" + ("$(6*7)" if NT else "$((6*7))") + "\r"}))
    buf, t0 = "", time.time()
    while "MOZOK-42" not in buf and time.time() - t0 < 60:      # завантажена машина CI запускає PowerShell довго
        try: m = json.loads(ws.recv(timeout=2))
        except TimeoutError: continue
        if m["t"] == "o": buf += m["d"]
    check("io roundtrip", "MOZOK-42" in buf)
    ws.send(json.dumps({"t": "r", "c": 100, "r": 30})); settle(lambda: any(x["id"] == tid and x["cols"] == 100 for x in reg.describe()["sessions"]))
    d = reg.describe(); me = [x for x in d["sessions"] if x["id"] == tid][0]
    check("resize + describe", me["cols"] == 100 and me["rows"] == 30 and me["kind"] == "tab" and d["host"]["ok"])
    ws.close()
    # повторне під'єднання отримує хвіст
    ws = connect(f"ws://127.0.0.1:{PORT}/sessions/{tid}/io?token={tok}"); ws.recv()
    tail = json.loads(ws.recv(timeout=5)); check("replay tail", tail["t"] == "o" and "MOZOK-42" in tail["d"])
    # вихід процесу
    ws.send(json.dumps({"t": "i", "d": "exit\r"})); got = None; t0 = time.time()
    while time.time() - t0 < 30:
        try: m = json.loads(ws.recv(timeout=2))
        except TimeoutError: continue
        except Exception: break
        if m["t"] == "x": got = m; break
    check("exit event", got is not None)
    ws.close(); ended(tid)
    me = [x for x in reg.describe()["sessions"] if x["id"] == tid][0]; check("exited state", me["alive"] is False)
    s2 = reg.reopen(tid); check("reopen same id", s2["id"] == tid and s2["alive"])
    try: connect(f"ws://127.0.0.1:{PORT}/sessions/{tid}/io?token=bad").recv(); check("ws bad token", False)
    except Exception: check("ws bad token", True)
    try: connect(f"ws://127.0.0.1:{PORT}/sessions/{tid}/io?token={tok}", origin="http://evil.example.com").recv(); check("ws foreign origin", False)
    except Exception: check("ws foreign origin", True)
    # обмеження й помилки
    for bad, kw in (("no provider", dict(provider="nope")), ("bad cwd", dict(provider="shell", cwd=NOWHERE)),
                    ("empty custom", dict(provider="custom", command="  "))):
        try: reg.open(**kw); check(bad, False)
        except ag.AgentError: check(bad, True)
    c = reg.open("custom", "", str(tmp), SHOW)
    w = connect(f"ws://127.0.0.1:{PORT}/sessions/{c['id']}/io?token={tok}"); w.recv(); buf, t0 = "", time.time()
    while "custom-ok" not in buf and time.time() - t0 < 30:      # першим може прийти саме керування екраном
        try: m = json.loads(w.recv(timeout=2))
        except TimeoutError: continue
        buf += m.get("d", "")
    check("custom command", "custom-ok" in buf); w.close()
    # відновлення після нового хоста: вкладки лишились у файлі, хост — свіжий
    reg2 = ag.AgentRegistry(log, PORT, tmp / "tabs.json", spawn_host=False)
    check("restore: nothing to do while sessions live", reg2.restore_after_host_start() == 0)
    reg._call(f"/sessions/{c['id']}/kill", {}); ended(c["id"]); reg._remove_dead(c["id"])
    reg3 = ag.AgentRegistry(log, PORT, tmp / "tabs.json", spawn_host=False)
    check("restore missing tab", reg3.restore_after_host_start() == 1 and reg3.restore_after_host_start() == 0)
    check("restored alive", [x for x in reg3.describe()["sessions"] if x["id"] == c["id"]][0]["alive"])
    # закриття
    check("close", reg.close(tid) == "Тест оболонки" and all(x["id"] != tid for x in reg.describe()["sessions"]))
    reg.close(c["id"]); check("tabs file empty", json.loads((tmp / "tabs.json").read_text(encoding="utf-8")) == [])
    # сталі сесії Claude
    cfg = tmp / "cfg"; (cfg / "projects" / "C--X").mkdir(parents=True)
    u = str(uuid.uuid4())
    a, resumed = ag.claude_session_args(u, "Назва", str(cfg)); check("first run: session-id", a == ["--session-id", u, "--name", "Назва"] and not resumed)
    (cfg / "projects" / "C--X" / (u + ".jsonl")).write_text("{}")
    a, resumed = ag.claude_session_args(u, "Назва", str(cfg)); check("later: resume", a[:2] == ["--resume", u] and resumed)
    # Jarvis у хості: сталий id, продовження, захист від кола
    ag._JARVIS_STATE = tmp / "jarvis.json"
    # заступник claude.exe: cmd терпить невідомі аргументи перед /c; друкує свій рядок запуску й чекає
    def fake_argv(sec):
        if not NT:                      # сценарій, що не зважає на прапорці CLI: останній аргумент — скільки чекати
            stub = tmp / "claude"; stub.write_text('#!/bin/sh\nfor a; do n=$a; done; echo started; sleep "$n"\n'); stub.chmod(0o755)
            return [str(stub), "-c", str(sec)]
        return ["cmd.exe", "/d", "/c", f"wmic process where processid=%RANDOM% get name >nul 2>&1 & echo started & ping -n {int(sec)+1} 127.0.0.1 >nul"]
    reg.launch_jarvis(fake_argv(30), {"CLAUDE_CONFIG_DIR": str(cfg)}, str(tmp), title="Jarvis")
    j = [x for x in reg.describe()["sessions"] if x["kind"] == "jarvis"][0]
    sid1 = j["session"]; check("jarvis session id", j["alive"] and uuid.UUID(sid1) and j["meta"]["resumed"] is False)
    settle(lambda: "--name Jarvis" in dict(list_processes()).get(j["pid"], "")); cl = dict(list_processes()).get(j["pid"], "")
    check("jarvis args order", ("--session-id " + sid1 + " --name Jarvis") in cl and cl.index("--session-id") < cl.index("/c" if NT else "-c")) or print(repr(cl))
    try: reg.launch_jarvis(fake_argv(30), {}, str(tmp), title="Jarvis"); check("no double jarvis", False)
    except ag.AgentError: check("no double jarvis", True)
    reg._call("/sessions/jarvis/kill", {}); ended("jarvis")
    (cfg / "projects" / "C--X" / (sid1 + ".jsonl")).write_text("{}")
    reg.launch_jarvis(fake_argv(0), {"CLAUDE_CONFIG_DIR": str(cfg)}, str(tmp), title="Jarvis")
    j = [x for x in reg.describe()["sessions"] if x["kind"] == "jarvis"][0]
    check("jarvis resumes same id", j["session"] == sid1 and j["meta"]["resumed"] is True)
    ended("jarvis")   # «продовження» вмерло за секунду → наступний запуск бере новий id
    reg.launch_jarvis(fake_argv(30), {"CLAUDE_CONFIG_DIR": str(cfg)}, str(tmp), title="Jarvis")
    j = [x for x in reg.describe()["sessions"] if x["kind"] == "jarvis"][0]
    check("broken resume → new id", j["session"] != sid1 and j["meta"]["resumed"] is False)
    reg._call("/sessions/jarvis/kill", {})
finally:
    host.terminate()
print(f"{ok} ok, {fail} fail")

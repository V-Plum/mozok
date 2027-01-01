"""«Спробувати без Home Assistant» кнопкою (AH-299): нагляд за процесом демо, його запускач і сторінка з демо-ядра."""
import json, logging, os, pathlib, subprocess, sys, tempfile, time, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
TMP = pathlib.Path(tempfile.mkdtemp())
os.environ["MOZOK_DATA"] = str(TMP / "data"); (TMP / "data" / "state").mkdir(parents=True)
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
ok = fail = 0
def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    print(("OK   " if cond else "FAIL ") + name)
def until(cond, sec=15):
    end = time.time() + sec
    while time.time() < end and not cond(): time.sleep(0.05)
    return bool(cond())

from aihome_cc import demo_try, i18n
import demo, demo_button, demo_page
log = logging.getLogger("demo-try"); log.addHandler(logging.NullHandler()); log.propagate = False

def fake(body):
    p = TMP / f"fake{len(list(TMP.glob('fake*')))}.py"
    p.write_text("import json, os, sys, time\n" + body, encoding="utf-8")
    return p
opened = []
GOOD = fake("print(json.dumps({'url': 'http://127.0.0.1:8797/?lang=' + sys.argv[1] + '&env=' + ','.join(k for k in os.environ if k.startswith(('MOZOK_', 'HA_', 'CC_')))}), flush=True)\nwhile os.read(0, 10): pass\n")

# ---- нагляд ----
check("nothing to open a page with, no button", demo_try.DemoTry(log, lambda: None, GOOD).public() is None and demo_try.DemoTry(log, lambda: opened.append, TMP / "none.py").public() is None)
d = demo_try.DemoTry(log, lambda: opened.append, GOOD)
check("at first it is off", d.public() == {"state": "off", "error": ""} and not d.show())
os.environ["MOZOK_OWNER_KEY"] = "secret"
try: d.start("en")
finally: os.environ.pop("MOZOK_OWNER_KEY")
check("a click starts it and the page opens by itself", until(lambda: opened) and d.public()["state"] == "on")
check("the demo's process gets nothing of the real Mozok", opened == ["http://127.0.0.1:8797/?lang=en&env="])
check("the address, with its token, is not shown", "8797" not in json.dumps(d.public()))
one = d._proc; d.start("uk"); check("a second click does not start another one", d._proc is one)
check("the page can be opened again", d.show() and len(opened) == 2)
d.stop(); check("ending it ends the process", d.public()["state"] == "off" and until(lambda: one.poll() is not None))
d.stop(); d.start("uk"); two = d._proc
check("it starts again after that", until(lambda: len(opened) == 3) and d.public()["state"] == "on")
two.kill(); check("a demo left from its own page is off here too, with no complaint", until(lambda: d.public() == {"state": "off", "error": ""}))
for code in ("ports", "page", "start"):
    e = demo_try.DemoTry(log, lambda: opened.append, fake(f"print(json.dumps({{'error': '{code}'}}))")); e.start("uk")
    check(f"why it did not start is told ({code})", until(lambda: e.public()["state"] == "off") and e.public()["error"] == demo_try.WHY[code] and i18n.tr(demo_try.WHY[code], "en") != demo_try.WHY[code])
notes = []; log.warning = lambda m, *a: notes.append(m % a)
e = demo_try.DemoTry(log, lambda: opened.append, fake("print(json.dumps({'error': 'start', 'why': 'OSError(6)'}))")); e.start("uk"); until(lambda: e.public()["state"] == "off")
check("the reason goes to the log, not to the window", any("OSError(6)" in n for n in notes) and "OSError" not in e.public()["error"])
e = demo_try.DemoTry(log, lambda: opened.append, fake("print('{oops')")); e.start("uk")
check("a process that says nothing sensible is a failed start", until(lambda: e.public()["state"] == "off") and e.public()["error"] == demo_try.WHY["start"])
was = len(opened); e = demo_try.DemoTry(log, lambda: opened.append, fake("print(json.dumps({'url': 'https://example.org/'}))")); e.start("uk")
check("only an address on this computer is opened", until(lambda: e.public()["state"] == "off") and len(opened) == was)
def broken(_u): raise OSError("no browser")
e = demo_try.DemoTry(log, lambda: broken, GOOD); e.start("uk")
check("no browser: the demo stays, with a hint", until(lambda: e.public() == {"state": "on", "error": demo_try.NO_BROWSER})); e.stop()
def nope(*_a, **_k): raise OSError("x")
e = demo_try.DemoTry(log, lambda: opened.append, GOOD, popen=nope); e.start("uk"); check("the process cannot be started: told at once", e.public() == {"state": "off", "error": demo_try.WHY["start"]})
e = demo_try.DemoTry(log, lambda: opened.append, fake("print(json.dumps({'url': 'http://127.0.0.1:8797/'}), flush=True)\ntime.sleep(60)")); e.start("uk")
until(lambda: e.public()["state"] == "on"); stuck = e._proc; e.stop(wait=0.3); check("one that does not end by itself is stopped", until(lambda: stuck.poll() is not None))

# ---- запускач ----
root = TMP / "temp"; root.mkdir()
def folder(name, mark, age):
    p = root / name; p.mkdir()
    if mark: (p / demo.MARK).write_text("x"); os.utime(p / demo.MARK, (time.time() - age,) * 2)
    return p
old, new, alien = folder(demo_button.PREFIX + "old", True, 90000), folder(demo_button.PREFIX + "new", True, 60), folder(demo_button.PREFIX + "alien", False, 0)
demo_try.sweep(root, time.time())
check("the mark is the same one the demo leaves", demo_try.MARK == demo.MARK)
check("folders of killed demos are swept a day later, and only marked ones", not old.exists() and new.exists() and alien.exists())
busy, demo.busy = demo.busy, lambda p: p in (8798, 8807)
check("a taken port moves the demo to the next free three", next(demo_button.free_ports()) == 8817)
demo.busy = lambda p: True; check("no free ports: none", list(demo_button.free_ports()) == []); demo.busy = busy
import socket
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); check("a port held silently counts as taken", demo.busy(s.getsockname()[1]))
import contextlib, io, threading
def launched(results):
    said, real = io.StringIO(), (demo.start, demo_button.free_ports); it = iter(results)
    def start(port, *_a, **_k):
        r = next(it)
        if r: return None, None, None, "tok"
        raise SystemExit("port trouble")
    demo.start, demo_button.free_ports = start, lambda: iter([1, 2, 3, 4])
    try:
        with contextlib.redirect_stdout(said): got = demo_button.launch(TMP / "data", "uk", threading.Event())
    finally: demo.start, demo_button.free_ports = real
    return got, said.getvalue()
check("a start that failed on one set of ports goes on to the next", launched([False, True])[0][0] == 2)
(TMP / "data" / "logs").mkdir(); (TMP / "data" / "logs" / "x.log").write_text("the last line of its log", encoding="utf-8")
got, said = launched([False] * 3); check("three failures: the reason comes with the end of the demo's log", got is None and json.loads(said)["error"] == "start" and "port trouble" in said and "the last line of its log" in said)

# ---- браузер ----
from aihome_cc import browser, ha_login, onboarding
import inspect
check("both the demo and signing in to Home Assistant open pages the same way", inspect.signature(ha_login.Login.__init__).parameters["browser"].default is browser.open_page and onboarding.open_page is browser.open_page)
went = []; keep_ = browser._by_explorer; browser._by_explorer = went.append
try:
    if sys.platform == "win32": check("a page is opened through Explorer, so that leaving Mozok does not close the browser", browser.open_page("http://127.0.0.1/") and went == ["http://127.0.0.1/"])
    try: browser.open_page("C:/Windows/notepad.exe"); bad = False
    except ValueError: bad = True
    check("anything but a page's address is refused", bad and len(went) < 2)
finally: browser._by_explorer = keep_
check("the real Mozok's ports are never tried", not {p + i for p in demo_button.PORTS for i in range(3)} & set(range(8787, 8792)))

quiet_exe = pathlib.Path(sys.executable).with_name("pythonw.exe")
if sys.platform == "win32" and quiet_exe.is_file():      # так ядро працює у встановленому Mozok: без консолі
    probe = (f"import sys, msvcrt, ctypes, subprocess; sys.path.insert(0, r'{ROOT / 'tools'}'); import demo; demo.end_with_launcher()\n"
             "k = ctypes.WinDLL('kernel32'); k.GetStdHandle.restype = ctypes.c_void_p; k.GetStdHandle.argtypes = [ctypes.c_ulong]\n"
             "print(k.GetStdHandle(0xFFFFFFF6) == msvcrt.get_osfhandle(0), subprocess.run(['cmd', '/c', 'echo ok'], capture_output=True, text=True).stdout.strip(), flush=True)")
    p = subprocess.Popen([str(quiet_exe), "-X", "utf8", "-c", probe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    check("without a console the demo core still has a working input, and can start programs", p.stdout.readline().strip() == "True ok"); p.stdin.close(); p.wait(10)

# ---- справжнє демо від кнопки до виходу ----
site = TMP / "site"; site.mkdir(); (site / "index.html").write_text("<!doctype html><script>1</script>made-up page", encoding="utf-8")
runner = TMP / "runner.py"      # той самий запускач, але зі сторінкою-заглушкою: інтерфейсу в чистому репозиторії не зібрано
core = TMP / "core.py"
core.write_text(f"import sys, pathlib; sys.path[:0] = [r'{ROOT / 'tools'}', r'{ROOT}']\nimport demo, demo_page\ndemo_page.web_dir = lambda: pathlib.Path(r'{site}')\ndemo.run_core()\n", encoding="utf-8")
runner.write_text(f"import sys, pathlib; sys.path[:0] = [r'{ROOT / 'tools'}', r'{ROOT}']\nimport demo, demo_button, demo_page, subprocess\n"
                  f"demo_page.web_dir = lambda: pathlib.Path(r'{site}')\nreal = subprocess.Popen\n"
                  f"demo.subprocess.Popen = lambda a, **k: real([*a[:3], r'{core}'] if a[-1] == '--core' else a, **k)\ndemo_button.main()\n", encoding="utf-8")
def get(url, token=None, post=None):
    r = urllib.request.Request(url, data=post, headers={"Content-Type": "application/json", "Accept-Language": "en", **({"Authorization": "Bearer " + token} if token else {})})
    with urllib.request.urlopen(r, timeout=10) as f: return f.status, dict(f.headers), f.read().decode()
opened.clear(); temp = TMP / "run"; temp.mkdir(); keep = {k: os.environ.get(k) for k in ("TEMP", "TMP", "TMPDIR")}
os.environ.update(TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp))
live = demo_try.DemoTry(log, lambda: opened.append, runner)
try:
    live.start("en"); check("the real demo starts from the button", until(lambda: opened or live.public()["error"], 90) and bool(opened))
    url = opened[0]; base, token = url.split("/?")[0], url.split("token=")[1]
    st, hd, page = get(url)
    check("its core serves the page itself, under the page's own rules", st == 200 and "made-up page" in page and "frame-ancestors 'none'" in hd.get("content-security-policy", ""))
    f = json.loads(get(base + "/api/v1/home", token)[2])["features"]
    check("the page knows it is a demo", f["demo"] is True)
    try: get(base + "/api/v1/state"); shut = False
    except urllib.error.HTTPError as x: shut = x.code in (401, 403)
    check("without the token the page's address gives nothing", shut)
    from websockets.sync.client import connect
    def live_channel(origin):
        try:
            with connect(base.replace("http", "ws") + "/api/v1/events?token=" + token, origin=origin, open_timeout=10) as w: return json.loads(w.recv(timeout=20)).get("type")
        except Exception as x: return type(x).__name__      # noqa: BLE001
    check("the live channel opens for the demo's own page and not for a strange one", live_channel(base) == "state" and live_channel("http://example.org") not in ("state", None))
    def copies():
        b = json.loads(get(base + "/api/v1/backups", token)[2])["targets"]
        return len(b) == 2 and len(list((next(temp.glob(demo_button.PREFIX + "*")) / "demo-copies").glob("*"))) == 2
    check("soon the page has copies made for real and a conversation, and nothing waits for the newcomer", until(copies, 60) and until(lambda: len(json.loads(get(base + "/api/v1/chats", token)[2])["chats"]) == 1)
          and json.loads(get(base + "/api/v1/approvals", token)[2])["pending"] == [])
    check("the page speaks the language of the made-up home", "&lang=en&" in url)
    def post(path, body):
        try: return 200, json.loads(get(base + path, token, json.dumps(body).encode())[2])
        except urllib.error.HTTPError as x: return x.code, json.loads(x.read())
    inside = next(temp.glob(demo_button.PREFIX + "*")); outside = TMP / "outside"; (outside / "src").mkdir(parents=True); (outside / "src" / "a.txt").write_text("real")
    row = lambda src, dst: {"save": {"title": "x", "type": "mirror", "sources": [str(src)], "dest": {"kind": "path", "path": str(dst)}, "schedule": {"daily": "03:00"}}, "confirmed": True}      # noqa: E731
    home_files = inside / "demo-home-files" / "notes"
    answers = [post("/api/v1/backups", row(outside / "src", inside / "z"))[0], post("/api/v1/backups", row(home_files, outside / "z"))[0], post("/api/v1/backups", row(home_files, inside / ".." / "z"))[0],
               post("/api/v1/backups", {"probe": {"kind": "path", "path": str(outside)}})[0], post("/api/v1/backups", {"probe": {"kind": "ssh", "host": "box", "path": "/a"}})[0]]
    check("backups in the demo never leave its folder", answers == [400] * 5 and post("/api/v1/backups", row(home_files, inside / "z"))[0] == 200)
    shut = [post("/api/v1/web", {"enabled": True}), post("/api/v1/notifications/telegram", {"token": "1:x"}), post("/api/v1/setup", {"telegram": {"token": "1:x"}})]
    check("no access from the network and no Telegram bot, and the page says so", all(c == 400 and "switched off in the demo" in b["error"] or print(c, b) for c, b in shut))
    refused = post("/api/v1/chats", {"title": "x", "provider": "codex"})
    codex = json.loads(get(base + "/api/v1/chats", token)[2])["codex"]
    check("a Codex installed on this computer is neither seen nor started", not codex["available"] and not codex["ready"] and refused[0] == 400 and "switched off in the demo" in refused[1]["error"])
    s = json.loads(get(base + "/api/v1/setup", token)[2]); check("a demo does not offer a demo inside itself", s["demo"] is None)
    check("its data is a throwaway folder", len(list(temp.glob(demo_button.PREFIX + "*"))) == 1)
    get(base + "/api/v1/shutdown", token, b'{"deliberate": true}')
    check("leaving the demo on its own page ends it for the real Mozok too, and its folder is gone", until(lambda: live.public() == {"state": "off", "error": ""}, 40) and not list(temp.glob(demo_button.PREFIX + "*")))
    opened.clear(); live.start("uk"); until(lambda: opened, 90); p = live._proc; port = int(opened[0].split(":")[2].split("/")[0]); live.stop()
    check("ending it from Mozok frees the ports and the folder", until(lambda: p.poll() is not None, 40) and not demo.busy(port) and not demo.busy(port + 1) and not list(temp.glob(demo_button.PREFIX + "*")))
    opened.clear(); live.start("uk"); p = live._proc; until(lambda: list(temp.glob(demo_button.PREFIX + "*"))); live.stop()
    check("a change of mind while it starts leaves nothing behind and opens nothing", until(lambda: p.poll() is not None, 40) and not list(temp.glob(demo_button.PREFIX + "*")) and not opened)
finally:
    live.stop(1)
    for k, v in keep.items():
        os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

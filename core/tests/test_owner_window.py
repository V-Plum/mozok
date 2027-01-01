"""Вікно на тому самому комп'ютері (AH-322): порт для нього відкрито й без доступу з мережі, вхід власника — без цифр."""
import asyncio, contextlib, importlib.util, io, json, logging, pathlib, socket, ssl, sys, tempfile, threading, time, types
import _env  # noqa: F401
from aihome_cc import owner_access as oa, owner_console as oc, seal as sl, web_access as wa, web_tls as wt
from aihome_cc.adapters import http_api

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1; print("  ok ", name)
    else: fail += 1; print("FAIL", name, extra)

tmp = pathlib.Path(tempfile.mkdtemp())
log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
class J:
    def __init__(s): s.rows = []
    def add(s, *a, **k): s.rows.append(a)
class Ring:
    def __init__(s): s.d = {}
    def get_password(s, a, b): return s.d.get((a, b))
    def set_password(s, a, b, v): s.d[(a, b)] = v
    def delete_password(s, a, b): s.d.pop((a, b), None)
oa.SCRYPT = {"n": 2 ** 4, "r": 8, "p": 1}
ring, K, LAN = Ring(), "k" * 43, "192.168.1.9"
def mkweb(near=True): return wa.WebAccess(log, tmp / "s.json", tmp / "ss.json", seal=sl.Seal(None, lambda: ring, "T", home="o"), need_key=True, near=near)
def no(fn, *a, part="", **k):
    try: fn(*a, **k)
    except wa.WebAccessError as e: return part in str(e)
    return False

# ---- хто входить, доки доступ із мережі вимкнено ----
web = mkweb(); own = oa.OwnerAccess(web, log, lambda: ring)
check("this computer, over IPv6 and mapped too; nobody else", all(web.lets_in(x) for x in ("127.0.0.1", "127.9.9.9", "::1", "::ffff:127.0.0.1")) and not any(web.lets_in(x) for x in (LAN, "::ffff:" + LAN, "", "junk")))
own.set_pin("123456"); s = own.invite(window=True)
check("a link for the window does not switch the network on", not web.enabled)
check("it is worth nothing from the network, and that does not spoil it", no(own.claim, s, "n", LAN, "", part="не підходить") and own.asked()["state"] == "wait")
c = own.claim(s, "Desk", "127.0.0.1", ""); tok, sess = own.take(c["ticket"], K)
check("from this computer: the owner at once, without digits", c["check"] == "" and sess["owner"] and web.auth(wa.joined(tok, K), "127.0.0.1")["owner"])
check("the same key from the network opens nothing", web.auth(wa.joined(tok, K), LAN) is None)
check("the link works once", no(own.claim, s, "n", "127.0.0.1", ""))
s = own.invite(window=True); own.cancel(s); check("the window went away: the link is dead", no(own.claim, s, "n", "127.0.0.1", ""))
web.configure(enabled=True); s = own.invite(); c = own.claim(s, "n", "127.0.0.1", "")
check("the console's own link still wants its digits, from here as well", len(c["check"]) == 4 and own.take(c["ticket"], K) is None); own.cancel(s)
web.configure(enabled=False)
code = web.new_code("view")["code"]
check("a code works here too", web.pair(code, "Desk 2", "127.0.0.1", key=K)[1]["level"] == "view")
for i in range(30): no(web.pair, "000000", "agent", "127.0.0.1", key=K)
code = web.new_code("view")["code"]; [no(web.pair, "x", "agent", "127.0.0.1", key=K) for _ in range(30)]
check("somebody guessing on this computer is stopped, and cannot spoil the next code", no(web.pair, code, "n", "127.0.0.1", key=K, part="Забагато") and web._code["tries"] == 0)
s = own.invite(window=True); c = own.claim(s, "Desk 3", "127.0.0.1", ""); check("...nor shut the owner's window out", own.take(c["ticket"], K)[1]["owner"])
code = web.new_code("view")["code"]; check("a code is not taken from the network", no(web.pair, code, "n", LAN, key=K, part="ввімкніть"))
again = mkweb(); check("nothing new in the sealed file", not again.changed and again.owners() and set(json.loads((tmp / "s.json").read_text(encoding="utf-8"))) == {"enabled", "port", "default_level"})
win = mkweb(near=False); check("on Windows everything is as it was", not win.lets_in("127.0.0.1") and no(win.new_code, part="ввімкніть"))

# ---- помічник, якого вікно запускає через pkexec ----
spec = importlib.util.spec_from_file_location("window_helper", pathlib.Path(__file__).resolve().parents[2] / "packaging/linux/setup/window.py")
sys.dont_write_bytecode = True; helper = importlib.util.module_from_spec(spec); spec.loader.exec_module(helper)
class Tls:
    context, error, plain = object(), "", False
    def fingerprints(s): return {"server": "AA", "ca": "CC:DD"}
    def describe(s): return {"error": "", "plain": False}
class Writer:
    def __init__(s): s.out = asyncio.Queue()
    def get_extra_info(s, _): return None
    def write(s, b): s.out.put_nowait(json.loads(b))
    async def drain(s): pass
    def close(s): s.out.put_nowait(None)
web.tls, web.near_up = Tls(), True
def run(pin, does=lambda got: None, gone=lambda: False):
    journal, out = J(), io.StringIO()
    async def go():
        loop, r, w = asyncio.get_running_loop(), asyncio.StreamReader(), Writer()
        talk = asyncio.create_task(oc.OwnerConsole(own, journal, log, addresses=lambda: [], uid=lambda s: 0).talk(r, w))
        async def one(ask):
            r.feed_data(json.dumps({**ask, "lang": "en"}).encode() + b"\n"); got = await asyncio.wait_for(w.out.get(), 20)
            if got and "secret" in got: does(got)
            return got
        try: return await asyncio.to_thread(lambda: helper.enter(lambda **a: asyncio.run_coroutine_threadsafe(one(a), loop).result(25), lambda: {"pin": pin}, gone))
        finally: r.feed_eof(); await asyncio.wait_for(talk, 20)
    with contextlib.redirect_stdout(out):
        try: code = asyncio.run(go())
        except OSError as e: code = str(e)
    return code, [json.loads(x) for x in out.getvalue().splitlines()], journal.rows
def comes(got): t = own.claim(got["secret"], "Ubuntu", "127.0.0.1", ""); own.take(t["ticket"], K)
code, said, rows = run(None, comes)
check("the helper: a link to this computer and the certificate, with no address in the network", code == 0 and said[0] == {"pin": True} and said[1]["url"] == f"https://127.0.0.1:{web.port}/" and said[1]["ca"] == "CC:DD" and said[-1] == {"state": "in"} and not web.enabled, (code, said))
check("the journal knows, without the secret", any("Видано посилання" in r[3] for r in rows) and said[1]["secret"] not in str(rows))
code, said, rows = run("new-pin", comes); check("a new PIN takes the place of the old one", code == 0 and own.unlock("x", "new-pin") and "new-pin" not in str(rows) + str(said))
code, said, rows = run("1"); check("a PIN that is too short is refused", "PIN" in str(code) and own.unlock("x", "new-pin"), code)
code, said, rows = run(None, gone=lambda: True); check("the window closed while it waited: the link is dead", code == 1 and no(own.claim, said[1]["secret"], "n", "127.0.0.1", ""))
web.near_up, oc.UP, web.listen_error = False, 0.3, "Порт 8788 зайнятий іншою програмою."
code, said, rows = run(None); check("the port is not open: it says why", "8788" in str(code) and len(said) == 1, (code, said))

# ---- справжній порт ----
def until(fn, sec=10):
    end = time.time() + sec
    while time.time() < end:
        if fn(): return True
        time.sleep(0.05)
    return False
with socket.socket() as s: s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]
f = types.SimpleNamespace(journal=J(), network=None, telegram=None, jobs=None, actions=None, ops=None, agents=None, chats=None, lifecycle=None)
f.web = w = wa.WebAccess(log, tmp / "ls.json", tmp / "lss.json", near=True); w.configure(port=PORT)
w.tls = live = wt.Tls(log, True, path=tmp / "live.json", vault=lambda: ring)
found = []
async def finder(port, tls=None):
    found.append(port); return types.SimpleNamespace(close=lambda: found.append("closed"))
http_api.discovery.start = finder
srv = http_api.HttpApi.__new__(http_api.HttpApi); srv.facade, srv.log, srv.static_dir, srv.port = f, log, None, 8787
loop, stop = asyncio.new_event_loop(), asyncio.Event()
th = threading.Thread(target=lambda: loop.run_until_complete(srv._lan_loop(stop, "SHELL" * 8)), daemon=True); th.start()
def hello(host):
    """Чи сервер за цією адресою бодай відповідає на рукостискання TLS."""
    try:
        with socket.create_connection((host, PORT), timeout=3) as raw, ssl._create_unverified_context().wrap_socket(raw) as s:
            s.sendall(b"GET /api/v1/web/hello HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"); return b"200" in s.recv(200)
    except OSError: return False
lan = next(iter(wa.lan_addresses()), None)
check("access off: the port serves this computer", until(lambda: w.near_up and hello("127.0.0.1")) and not w.listening)
check("...nothing answers in the network, and discovery is silent", not found and (lan is None or not hello(lan)), (found, lan))
w.need_key = True; f.owner = mine = oa.OwnerAccess(w, log, lambda: ring); mine.set_pin("123456")
t = mine.claim(mine.invite(window=True), "Desk", "127.0.0.1", ""); tok = mine.take(t["ticket"], K)[0]
def me(key):
    with socket.create_connection(("127.0.0.1", PORT), timeout=3) as raw, ssl._create_unverified_context().wrap_socket(raw) as s:
        s.sendall(f"GET /api/v1/web/me HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\nCookie: __Host-mozok_session={tok}\r\nX-Mozok-Device: {key}\r\nConnection: close\r\n\r\n".encode())
        return s.recv(20)
check("...and the owner's window is in, with both halves of its key", b"200" in me(K) and b"401" in me("x" * 43), (me(K), me("x")))
w.configure(enabled=True); check("access on: the network comes in too", until(lambda: w.listening and hello("127.0.0.1")) and found == [PORT] and (lan is None or hello(lan)))
w.configure(enabled=False); check("off again: only this computer", until(lambda: w.near_up and not w.listening and hello("127.0.0.1")) and until(lambda: "closed" in found) and (lan is None or not hello(lan)))
loop.call_soon_threadsafe(stop.set); th.join(15); check("it stops", not th.is_alive())
print("RESULT", ok, "ok,", fail, "failed"); raise SystemExit(1 if fail else 0)

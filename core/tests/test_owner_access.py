"""Вхід власника без вікна застосунку (AH-317): посилання з консолі, PIN, канал root і сама команда `mozok owner`."""
import asyncio, importlib.machinery, importlib.util, json, logging, pathlib, tempfile, types
import _env  # noqa: F401
from aihome_cc import i18n, owner_access as oa, owner_console as oc, seal as sl, web_access as wa
from aihome_cc.adapters import http_api
from starlette.testclient import TestClient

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
    def tail(s, n): return []
class Ring:
    def __init__(s): s.d = {}
    def get_password(s, a, b): return s.d.get((a, b))
    def set_password(s, a, b, v): s.d[(a, b)] = v
    def delete_password(s, a, b): s.d.pop((a, b), None)
oa.SCRYPT = {"n": 2 ** 4, "r": 8, "p": 1}
ring, clock = Ring(), [1000.0]
def mkweb(): return wa.WebAccess(log, tmp / "s.json", tmp / "ss.json", clock=lambda: clock[0], seal=sl.Seal(None, lambda: ring, "T", home="o"), need_key=True)
web = mkweb()
class Tls:
    plain, context, error, ready = False, object(), "", True
    def covers(s, ip): return s.ready
    def fingerprints(s): return {"server": "AA:BB", "ca": "CC:DD"}
    def describe(s): return {"error": "", "plain": False}
    def ca_pem(s): return None
web.tls = Tls()
def mk(): return oa.OwnerAccess(web, log, lambda: ring, clock=lambda: clock[0])
own = mk()
def no(fn, *a, part="", **k):
    try: fn(*a, **k)
    except wa.WebAccessError as e: return part in str(e) and (getattr(e, "wait", 0) or True)
    return False

# ---- PIN ----
check("no link before there is a PIN", no(own.invite, part="PIN ще не задано") and not web.enabled)
check("a short or an endless PIN is refused", no(own.set_pin, "12345") and no(own.set_pin, "1" * 65) and no(own.invite, pin="1") and not own.has_pin())
own.set_pin("відро-7")
check("the PIN is not kept in the clear", "відро-7" not in str(ring.d))
key = own.unlock("s1", "відро-7")
check("the right PIN opens this session and no other", own.opened("s1", key) and not own.opened("s2", key) and not own.opened("s1", "x") and not own.opened("s1", ""))
clock[0] += 800; check("use prolongs it", own.opened("s1", key)); clock[0] += 800
check("...", own.opened("s1", key)); clock[0] += 901
check("fifteen quiet minutes close it", not own.opened("s1", key) and not own.opened("s1", key))
key = own.unlock("s1", "відро-7"); own.close("s1"); check("it can be closed at once", not own.opened("s1", key))
waits = []
for _ in range(9):
    try: own.unlock("s1", "wrong!")
    except oa.OwnerError as e: waits.append(e.wait); clock[0] += e.wait
check("wrong attempts: the pause grows to fifteen minutes", waits == [0, 0, 30, 60, 120, 240, 480, 900, 900], waits)
try: own.unlock("s1", "wrong!")
except oa.OwnerError: pass
own = mk()
check("the pause outlives a restart, and the right PIN waits too", no(own.unlock, "s1", "відро-7", part="Забагато") is not True and no(own.unlock, "s1", "відро-7", part="Забагато") > 800)
clock[0] -= 10 ** 6; 
check("a clock set back: fifteen minutes from now, not until the old time comes", no(own.unlock, "s1", "відро-7") <= 901 and (clock.__setitem__(0, clock[0] + 901) or own.unlock("s1", "відро-7")))
clock[0] += 10 ** 6
check("after the pause the right PIN works and the count starts over", own.unlock("s1", "відро-7") and no(own.unlock, "s1", "wrong!", part="не підходить") is True)
count = []
class Dying(Ring):
    def set_password(s, a, b, v): count.append(json.loads(v)["fails"]); raise OSError("disk")
was, dying = own._vault, Dying(); dying.d = ring.d; own._vault = lambda: dying
try: own.unlock("s1", "відро-7"); check("an attempt that cannot be written down is not made", False)
except OSError: check("an attempt that cannot be written down is not made", count == [2])
own._vault = was
key = own.unlock("s1", "відро-7"); own.set_pin("new-pin"); check("a new PIN closes what the old one opened", not own.opened("s1", key) and no(own.unlock, "s1", "відро-7"))

# ---- посилання ----
secret = own.invite()
check("a link switches access from the network on", web.enabled and own.asked()["state"] == "wait")
check("a wrong secret is refused and does not spoil the link", all(no(own.claim, "x" * 32, "n", "192.168.1.9", "") for _ in range(50)) and own.asked()["state"] == "wait")
c = own.claim(secret, "  My \x1b[31m  PC ", "192.168.1.9", "Mozilla\x1b]0;evil\x07")
check("the second to bring the link is refused", no(own.claim, secret, "n", "192.168.1.66", "", part="іншому пристрої"))
a = own.asked()
check("the console learns who asks, without control characters", a["state"] == "claim" and a["ip"] == "192.168.1.9" and "check" not in a and "\x1b" not in a["agent"] + a["name"] and "\x07" not in a["agent"], a)
check("nobody is in before the answer", own.take(c["ticket"], "k" * 43) is None and not web.owners() and no(own.take, "other", "k"))
own.answer(c["check"])
tok, sess = own.take(c["ticket"], "k" * 43)
check("yes: a full session with the owner's mark", sess["owner"] and sess["level"] == "full" and web.auth(wa.joined(tok, "k" * 43))["owner"] and web.auth(tok) is None and own.asked()["state"] == "in")
check("the ticket works once", no(own.take, c["ticket"], "k"))
check("an ordinary device has no mark", web.pair(web.new_code("full")["code"], "p", "192.168.1.7", key="q" * 43)[1]["owner"] is False)
check("the owner's level cannot be lowered, only revoked", no(web.set_level, sess["id"], "view", part="відкликати"))
again = mkweb(); check("the mark is under the seal and outlives a restart", again.owners() and not again.changed)
raw = json.loads((tmp / "ss.json").read_text(encoding="utf-8")); raw[-1]["owner"] = True; saved = (tmp / "ss.json").read_text(encoding="utf-8")
(tmp / "ss.json").write_text(json.dumps(raw), encoding="utf-8"); bad = mkweb(); check("a mark written by hand gives nothing", bad.changed == ["sessions"] and not bad.owners()); (tmp / "ss.json").write_text(saved, encoding="utf-8")
s2 = own.invite(); c = own.claim(s2, "n", "192.168.1.66", ""); own.answer("")
check("no: refused, and the link is dead", no(own.take, c["ticket"], "k", part="не підтвердили") and no(own.claim, s2, "n", "192.168.1.9", "") and len(web.owners()) == 1)
s3 = own.invite(); clock[0] += 601; check("ten minutes, then the link is dead", no(own.claim, s3, "n", "192.168.1.9", "") and own.asked()["state"] == "gone")
s4 = own.invite(); s5 = own.invite(); check("a new link replaces the old one", no(own.claim, s4, "n", "192.168.1.9", "") and own.mine(s5) and not own.mine(s4))
for i in range(25):
    try: web.pair(web.new_code("view")["code"], f"d{i}", "192.168.1.7", key="q" * 43)
    except wa.WebAccessError: break
c = own.claim(s5, "New PC", "192.168.1.9", ""); own.answer(c["check"]); own.take(c["ticket"], "z" * 43)
check("the owner gets in even when every place is taken", len(web._sessions) == wa.MAX_SESSIONS and any(s["name"] == "New PC" for s in web.owners()))
own.invite(pin="third-pin", reset=True); check("reset: every owner's device is revoked, a new PIN is a must", not web.owners() and no(own.invite, reset=True) and own.unlock("s9", "third-pin"))

# ---- сторінка ----
f = types.SimpleNamespace(journal=J(), web=web, owner=own, network=None, telegram=None, jobs=None, ops=None, agents=None, chats=None, lifecycle=None, actions=None)
app = http_api.build_app(f, "SHELL" * 8, lan=True)
def client(scheme="https"): return TestClient(app, base_url=f"{scheme}://192.168.1.10:8788", client=("192.168.1.9", 5000))
for s in web._sessions[:5]: web.revoke(s["id"])
c = client(); U = "/api/v1/web/owner"
check("the page learns that the owner comes in here", c.get("/api/v1/web/hello").json()["owner"] is True)
s = own.invite()
check("without encryption the link is not taken", client("http").post(U, json={"secret": s, "name": "x"}).status_code == 403 and own.asked()["state"] == "wait")
r = c.post(U, json={"secret": "nope", "name": "x"}, headers={"accept-language": "en"}); check("a refusal is translated", r.status_code == 403 and "sudo mozok owner" in r.json()["error"] and "The owner" in r.json()["error"], r.text)
t = c.post(U, json={"secret": s, "name": "Laptop"}).json()
check("the page waits for the console", c.post(U, json={"ticket": t["ticket"]}).json() == {"state": "wait"} and "set-cookie" not in c.post(U, json={"ticket": t["ticket"]}).headers)
own.answer(t["check"]); r = c.post(U, json={"ticket": t["ticket"]}); H = {"X-Mozok-Device": r.json().get("device_key", "")}
check("then it is in, with both halves of a key", r.json()["state"] == "in" and "__Host-mozok_session" in r.headers["set-cookie"] and c.get("/api/v1/web/me", headers=H).status_code == 200 and c.get("/api/v1/web/me").status_code == 401)
keep, web._just, web._verify = web._verify, {"settings"}, lambda force=False: None
check("files changed outside Mozok: the console says so and gives no link", no(own.invite, part="не через Mozok")); web._just, web._verify = set(), keep
n = len(web._sessions); s = own.invite(); t = c.post(U, json={"secret": s, "name": "Laptop"}, headers=H).json(); own.answer(t["check"]); r = c.post(U, json={"ticket": t["ticket"]}, headers=H)
check("the same browser once more replaces its old session", r.json()["state"] == "in" and len(web._sessions) == n and c.get("/api/v1/web/me", headers=H).status_code == 401)
f.owner = None; check("where there is an app window there is no such door", c.post(U, json={"secret": "x"}).status_code == 404 and "owner" not in c.get("/api/v1/web/hello").json()); f.owner = own
H = {"X-Mozok-Device": r.json()["device_key"]}

# ---- канал root і команда ----
class Writer:
    def __init__(s): s.out, s.closed = asyncio.Queue(), False
    def get_extra_info(s, _): return None
    def write(s, b): s.out.put_nowait(json.loads(b))
    async def drain(s): pass
    def close(s): s.closed = True; s.out.put_nowait(None)
path = pathlib.Path(__file__).resolve().parents[2] / "packaging/linux/mozok"
loader = importlib.machinery.SourceFileLoader("mozok_command", str(path)); cmd = importlib.util.module_from_spec(importlib.util.spec_from_loader("mozok_command", loader))
import sys; sys.dont_write_bytecode = True; loader.exec_module(cmd); cmd.UK = False

def console(answers, pins, browser=None, uid=0, **flags):
    """Справжня команда проти справжнього каналу; browser(links) — що робить браузер, коли посилання надруковано."""
    said, journal = [], J()
    async def go():
        loop, r, w = asyncio.get_running_loop(), asyncio.StreamReader(), Writer()
        talk = asyncio.create_task(oc.OwnerConsole(own, journal, log, addresses=lambda: ["192.168.1.10"], uid=lambda s: uid).talk(r, w))
        async def one(ask):
            r.feed_data(json.dumps({**ask, "lang": "en"}).encode() + b"\n"); got = await asyncio.wait_for(w.out.get(), 20)
            if got is None: raise OSError("closed")
            return got
        def call(**ask): return asyncio.run_coroutine_threadsafe(one(ask), loop).result(25)
        def say(x):
            said.append(x)
            if browser and "#owner=" in x: browser(x.split("#owner=")[1])
        try: return await asyncio.to_thread(lambda: cmd.owner(call, lambda q: (said.append(q), (lambda a: a() if callable(a) else a)(answers.pop(0)))[1], lambda q: pins.pop(0), say, **flags))
        finally: r.feed_eof(); await asyncio.wait_for(talk, 20)
    try: code = asyncio.run(go())
    except (OSError, cmd.Refused, IndexError) as e: code = repr(e)
    return code, "\n".join(said), journal.rows
web.listening = True
box = {}
DIGITS = lambda: box["ticket"]["check"]      # noqa: E731
def opens(secret): box["ticket"] = c.post(U, json={"secret": secret, "name": "Desk"}).json()
code, text, rows = console([lambda: f"{(int(DIGITS()) + 1) % 10000:04d}", DIGITS], [], lambda s: (opens(s), __import__("threading").Timer(1, lambda: box.update(got=c.post(U, json={"ticket": box["ticket"]["ticket"]}).json())).start()))
check("the command: a link, the fingerprints, the digits, and the browser is in", code == 0 and "https://192.168.1.10:8788/#owner=" in text and "AA:BB" in text and box["ticket"]["check"] not in text and "not the digits" in text and box["got"]["state"] == "in" and "owner's device" in text, (code, text))
check("the journal says what the console did, without the secret or the PIN", any("Видано посилання" in r[3] for r in rows) and "#owner" not in str(rows))
other = lambda: f"{(int(box['ticket']['check']) + 1) % 10000:04d}"      # noqa: E731
code, text, rows = console([other, other, other], [], opens); check("the command: wrong digits three times refuse the browser", code == 1 and text.count("not the digits") == 2 and c.post(U, json={"ticket": box["ticket"]["ticket"]}).status_code == 403, (code, text))
code, text, rows = console([""], [], opens); check("the command: no", code == 1 and c.post(U, json={"ticket": box["ticket"]["ticket"]}).status_code == 403, (code, text))
code, text, rows = console([], [], lambda s: box.update(secret=s) or (_ for _ in ()).throw(OSError("terminal closed")))
check("the terminal was closed: its link is dead", c.post(U, json={"secret": box["secret"], "name": "x"}).status_code == 403)
code, text, rows = console(["yes", ""], ["12345", "pin-four", "pin-5555", "pin-four", "pin-four"], opens, reset=True)
check("--reset: a PIN typed twice, every owner's device revoked", "do not match" in text and "6 to 64" in text and not web.owners() and own.unlock("x", "pin-four") and any("відкликано" in r[3] for r in rows), (code, text, rows))
web.configure(enabled=False); code, text, rows = console(["no"], []); check("access from the network is not switched on without a yes", code == 1 and not web.enabled and "Turn it on" in text)
code, text, rows = console([], [], uid=1000); check("anyone but root gets nothing at all", "closed" in str(code) and not text, code)
Tls.ready = False; web.listen_error = "Порт 8788 зайнятий іншою програмою."; oc.UP = 0.5
code, text, rows = console(["yes"], []); check("the port did not open: the command says why, no link is left", "Refused" in str(code) and own.asked()["state"] == "gone" and not web.enabled and any("порт не відкрився" in r[3] for r in rows), (code, rows))
Tls.ready = True; web.configure(enabled=True)
def steals(_): own.claim(own.invite(), "Stranger", "192.168.1.66", "")
code, text, rows = console([], [], steals); check("another console gave a link: its visitor is not shown here", code == 1 and "Stranger" not in text and own.asked()["state"] == "claim", (code, text))
local = TestClient(app, base_url="https://192.168.1.10:8788", client=("127.0.0.1", 5000))
check("only the server's own addresses are its own", oc.is_here("127.0.0.1") and not oc.is_here("192.0.2.7") and not oc.is_here("nonsense"))
code, text, rows = console([""], [], lambda s: local.post(U, json={"secret": s, "name": "Agent"})); check("a browser on the server itself: the console warns", "Agents run there too" in text, text)
while len(web._sessions) < wa.MAX_SESSIONS: web.pair(web.new_code("view")["code"], "d", "192.168.1.7", key="q" * 43)
mine = web._sessions[-1]; names = {s["id"] for s in web._sessions}; t = own.claim(own.invite(), "n", "192.168.1.9", ""); own.answer(t["check"]); own.take(t["ticket"], "z" * 43, mine["id"])
check("with every place taken, the same browser takes its own place and nobody else's", names - {s["id"] for s in web._sessions} == {mine["id"]})
check("odd characters are a refusal, not a crash", c.post(U, content=b'{"secret": "\\ud800"}').status_code == 403)
for x in (oa.BAD_LINK, oa.USED_LINK, oa.SAID_NO, oa.NO_PIN, oa.BAD_PIN, oa.SHORT_PIN): check("has English: " + x[:30], i18n.tr(x, "en") != x)

print("RESULT", ok, "ok,", fail, "failed"); raise SystemExit(1 if fail else 0)

"""Шифрування мережевого порту (AH-187): сертифікати, один порт на HTTPS і HTTP, заміна ключа пристрою. Справжні
з'єднання — лише на 127.0.0.1 і на вільному порту, сховище паролів — у пам'яті."""
import asyncio, base64, hashlib, http.client, json, logging, pathlib, socket, ssl, struct, sys, tempfile, threading, time
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import discovery, seal as sl, web_access as wa, web_tls as wt
from aihome_cc.adapters import http_api
from cryptography import x509

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False


class Ring:
    """Сховище паролів; down — не відповідає."""
    def __init__(s): s.d, s.down = {}, False
    def _up(s):
        if s.down: raise RuntimeError("down")
    def get_password(s, a, b): s._up(); return s.d.get((a, b))
    def set_password(s, a, b, v): s._up(); s.d[(a, b)] = v
    def delete_password(s, a, b): s._up(); s.d.pop((a, b), None)


now = [time.time()]
ips = ["192.168.1.2"]
name = ["home-pc", "home-pc.lan"]
ring = Ring()
def mk(n="a", used=False, r=ring, seal=True):
    return wt.Tls(log, used, path=tmp / f"{n}.json", seal=sl.Seal(None, lambda: r, "T", home=n) if seal else None, vault=lambda: r,
                  clock=lambda: now[0], host=lambda: tuple(name), addresses=lambda: list(ips))

# ---- сертифікати ----
t = mk()
check("a new install does not accept plain connections", t.plain is False and t.describe()["on"] is False and t.ca_pem() is None)
check("a new certificate is made", t.ensure() and t.context is not None and t.error == "")
ca, leaf = t._ca, t._leaf
nc = ca.extensions.get_extension_for_class(x509.NameConstraints)
nets = {str(n.value) for n in nc.value.permitted_subtrees if isinstance(n, x509.IPAddress)}
check("the CA is limited: this computer's names, private addresses, web servers only, no further CAs",
      nc.critical and set(wt._allowed(ca)) == {"home-pc", *(f"home-pc.{s}" for s in wt.SUFFIXES)} and nets == set(wt.PRIVATE_NETS)
      and list(ca.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value) == [x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]
      and ca.extensions.get_extension_for_class(x509.BasicConstraints).value.path_length == 0)
san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
check("the server certificate names the computer and its address", "home-pc" in san.get_values_for_type(x509.DNSName)
      and [str(i) for i in san.get_values_for_type(x509.IPAddress)] == ["192.168.1.2"])
check("…and lives short enough for iOS", (leaf.not_valid_after_utc - leaf.not_valid_before_utc).days <= 825)
check("no private key in the state file or left in the temp folder", "PRIVATE" not in (tmp / "a.json").read_text() and ring.d
      and not list(pathlib.Path(tempfile.gettempdir()).glob("mozok-tls-*")))
fp = t.describe()["key"]
check("the short key is the start of the CA fingerprint", fp.replace(" ", "").lower() == hashlib.sha256(wt._der(t._ca)).hexdigest()[:20] and len(fp) == 24)
again = mk(); again.ensure()
check("a restart keeps both certificates", again._ca == ca and again._leaf == leaf and not again.notes)
ips.append("192.168.1.3"); again.ensure()
check("a new address: a new server certificate from the same CA", again._ca == ca and again._leaf != leaf and again.describe()["key"] == fp)
keep = again._leaf; ips.pop(0); again.ensure()
check("an address that went away changes nothing", again._leaf == keep)
now[0] += (wt.LEAF_DAYS - 20) * 86400; again.ensure()
check("a certificate close to its end is replaced, the CA stays", again._leaf != keep and again._ca == ca)
now[0] = time.time()
moved = mk("moved", r=Ring()); moved.ensure(); now[0] += 300 * 86400; ips.append("192.168.1.4"); moved.ensure(); now[0] += 80 * 86400; moved.ensure()
check("neither certificate runs out while the core works", all(c.not_valid_after_utc.timestamp() > now[0] + 30 * 86400 for c in (moved._leaf, moved._named)))
ips.remove("192.168.1.4"); now[0] = time.time()
again = mk(); again.ensure()
check("a certificate from the future (the clock went back) is replaced", again._leaf.not_valid_before_utc.timestamp() < now[0] and again._ca == ca)
name[:] = ["other-pc", ""]; ren = mk(); ren.ensure()
check("a renamed computer keeps its CA, says the name is not covered, and still works by address", ren._ca == ca and ren.describe()["named"] is False and ren.context is not None)
ren.ensure(renew=True)
check("a new certificate on request covers the new name", ren._ca != ca and ren.describe()["named"] and ren.notes[-1][0] == "web.tls")
name[:] = ["комп'ютер", ""]; odd = mk("odd", r=Ring())
check("a name that cannot be in a certificate: address only", odd.ensure() and odd.describe()["named"] is False)
name[:] = ["home-pc", "home-pc.lan"]
ips[:] = ["192.168.1.2", "198.18.0.1", "8.8.8.8"]; vpn = mk("vpn", r=Ring()); vpn.ensure()
check("an address the CA does not allow stays out of the certificate", [str(i) for i in vpn._leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)] == ["192.168.1.2"])
check("the certificate for connections by name has no addresses", vpn._named.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress) == [])
ips[:] = ["192.168.1.3"]

# ---- сховище мовчить ----
r2 = Ring(); d = mk("d", r=r2); d.ensure(); key = d.describe()["key"]
r2.down = True; d2 = mk("d", r=r2)
check("the password store is silent: no TLS, no new key, an explanation", d2.ensure() is False and d2.context is None and "Сховище" not in d2.error and "сховище паролів" in d2.error)
r2.down = False; now[0] += 31; d2 = mk("d", r=r2)
check("…and the same key once it answers", d2.ensure() and d2.describe()["key"] == key)
r2.down = True
try: d2.ensure(renew=True); check("renewing with a silent store fails loudly", False)
except wt.TlsError: check("renewing with a silent store fails loudly and keeps the old one", d2.context is not None and d2.describe()["key"] == key)
r2.down = False
save = d2._save
def broken(*a): raise OSError("disk")
d2._save = broken
try: d2.ensure(renew=True)
except wt.TlsError: pass
d2._save = save
d3 = mk("d", r=r2); d3.ensure()
check("a renewal that could not be written puts the old keys back", d3.describe()["key"] == key)
(tmp / "d.json").unlink(); d5 = mk("d", used=True, r=r2); d5.ensure()
check("the state file is gone: the CA comes back from the password store", d5.describe()["key"] == key and d5.plain is False)
(tmp / "d.json").write_text("{half"); d5 = mk("d", r=r2); d5.ensure()
check("…and when the file is broken", d5.describe()["key"] == key and d5.changed)
r2.down = True; now[0] += 31; d6 = mk("d", r=r2); d6.ensure(); d6.set_plain(True); r2.down = False; now[0] += 31; d6.ensure()
check("allowing http while the store is silent keeps the certificate", d6.describe()["key"] == key and d6.plain is True)
d7 = mk("d", r=r2); d7.ensure()
check("…also after a restart", d7.describe()["key"] == key)
check("every record fits the Windows limit", all(len(v.encode("utf-16-le")) <= 2560 for v in r2.d.values()))
r2.d.pop(("Mozok", d3._user)); d4 = mk("d", r=r2); d4.ensure()
check("the key is really gone: a new certificate and a line in the journal", d4.describe()["key"] != key and d4.notes)

# ---- дозвіл на HTTP ----
u = mk("u", used=True, r=Ring())
check("an install that already served devices keeps plain connections", u.plain is True)
try: u.set_plain(False); check("plain cannot be switched off before TLS works", False)
except wt.TlsError: check("plain cannot be switched off before TLS works", u.plain is True)
r3 = Ring(); u = mk("u", used=True, r=r3); u.ensure()
check("…and remembers it", mk("u", used=False, r=r3).plain is True)
u.set_plain(False)
check("the choice is kept", mk("u", used=True, r=r3).plain is False)
raw = json.loads((tmp / "u.json").read_text()); raw["plain"] = True; (tmp / "u.json").write_text(json.dumps(raw))
bad = mk("u", used=True, r=r3)
check("a file changed not by Mozok cannot allow plain connections", bad.plain is False and bad.changed and bad.notes[0][0] == "web.unsigned")
bad.ensure(); bad.accept()
check("accepted: sealed as it works now", not mk("u", r=r3).changed and mk("u", r=r3).plain is False)
(tmp / "u.json").unlink()
check("…nor can deleting it", mk("u", used=True, r=r3).plain is False)

# ---- заміна ключа пристрою ----
clock = [1000.0]
w = wa.WebAccess(log, tmp / "s.json", tmp / "ss.json", clock=lambda: clock[0]); w.configure(enabled=True)
check("used() tells an install that serves devices", w.used() and not wa.WebAccess(log, tmp / "no.json", tmp / "no2.json").used())
old, sess = w.pair(w.new_code()["code"], "Phone", "192.168.1.5")
new = w.rotate(old)
check("both keys work until the device comes with the new one", new and w.auth(old)["id"] == sess["id"] and w.rotate(old) == new)
clock[0] += 9999
check("…however long that takes", w.auth(old) is not None and w.auth(new)["id"] == sess["id"])
clock[0] += 61
check("once the new key is in use, the old one is not worth a new key", w.rotate(old) is None)
check("a minute after that the old key is dead", w.auth(old) is None and w.rotate(old) is None and w.auth(new) is not None)
check("only the new key is on disk", hashlib.sha256(new.encode()).hexdigest() in (tmp / "ss.json").read_text() and hashlib.sha256(old.encode()).hexdigest() not in (tmp / "ss.json").read_text())
kept = (tmp / "ss.json").read_text(); n1 = w.rotate(new)
check("a pending rotation leaves the file as it was: an older core reads it, a restart loses nobody", (tmp / "ss.json").read_text() == kept)
w3 = wa.WebAccess(log, tmp / "s.json", tmp / "ss.json", clock=lambda: clock[0])
check("the core restarts before the device got its new key: the old one works and is replaced again", w3.auth(new) and w3.auth(n1) is None and (n3 := w3.rotate(new)) and n3 != n1 and w3.auth(n3) and w3.rotate(new) is None)
real_commit = w3._commit
def no_disk(*a): raise OSError("disk")
n4 = w3.rotate(n3); w3._commit = no_disk
check("the new key could not be written: both work", w3.auth(n4) and w3.auth(n3) and w3.pending(sess["id"])); w3._commit = real_commit
check("…and it is written the next time", w3.auth(n4) and hashlib.sha256(n4.encode()).hexdigest() in (tmp / "ss.json").read_text() and not w3.pending(sess["id"])); n3 = n4
w = w3; new = n3; n2 = w.rotate(new); w.revoke(sess["id"])
check("a revoked device: neither key works", w.auth(new) is None and w.auth(n2) is None)
o, s2 = w.pair(w.new_code()["code"], "P2", "192.168.1.5"); n = w.rotate(o); w.revoke_token(o)
check("a device that leaves with its old key is gone too", w.auth(n) is None and w.auth(o) is None)

# ---- справжній порт ----
class J:
    rows = []
    def add(s, *a, **k): s.rows.append(a)
class F: pass
ips[:] = ["127.0.0.1"]
host = socket.gethostname(); name[:] = [host, ""]
with socket.socket() as s: s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]
f = F(); f.journal = J(); f.network = f.telegram = f.jobs = f.actions = f.ops = None
f.web = w = wa.WebAccess(log, tmp / "ls.json", tmp / "lss.json"); w.configure(enabled=True, port=PORT)
w.tls = live = mk("live", used=True, r=Ring()); now[0] = time.time()
static = tmp / "web"; static.mkdir(); (static / "index.html").write_text("<html>mozok</html>", encoding="utf-8")
http_api.state_mod.build = lambda fac: {"state": "ok", "problems": 0, "mute": {"active": False}, "at": 1}
found = []
async def no_finder(port, tls=lambda: False):
    found.append((port, tls))
    class T:
        def close(s): pass
    return T()
http_api.discovery.start = no_finder
srv = http_api.HttpApi.__new__(http_api.HttpApi)
srv.facade, srv.log, srv.static_dir, srv.port = f, log, static, 8787
class Rows(logging.Handler):
    rows = []
    def emit(s, r): s.rows.append(r.getMessage())
slog = logging.getLogger("stop-test"); slog.addHandler(Rows()); slog.propagate = False
servers, Server_ = [], http_api.uvicorn.Server
http_api.uvicorn.Server = lambda c: servers.append(Server_(c)) or servers[-1]
loop = asyncio.new_event_loop(); stop = asyncio.Event()
def run():
    asyncio.set_event_loop(loop); loop.run_until_complete(srv._lan_loop(stop, "SHELL" * 8))
th = threading.Thread(target=run, daemon=True); th.start()
def until(fn, sec=10):
    end = time.time() + sec
    while time.time() < end:
        if fn(): return True
        time.sleep(0.05)
    return False
def answers():
    try: socket.create_connection(("127.0.0.1", PORT), timeout=1).close(); return True
    except OSError: return False
check("the port opens", until(lambda: w.listening and live.context and answers()) and w.describe()["error"] == "")
def trust():
    c = ssl.create_default_context(cadata=live.ca_pem()); return c
def get(path, tls=True, method="GET", body=None, headers=None, h="127.0.0.1", ctx=None):
    c = http.client.HTTPSConnection(h, PORT, timeout=8, context=ctx or trust()) if tls else http.client.HTTPConnection(h, PORT, timeout=8)
    try:
        c.request(method, path, body, headers or {}); r = c.getresponse(); return r.status, {**dict(r.getheaders()), **({"set-cookie": "\n".join(r.headers.get_all("set-cookie"))} if r.headers.get("set-cookie") else {})}, r.read()
    finally: c.close()
st, hd, b = get("/api/v1/web/hello")
check("https on the port, verified against the CA alone, by address", st == 200 and json.loads(b)["tls"] is True)
check("…and by the computer's name", socket.gethostbyname(host) and get("/api/v1/web/hello", h=host)[0] == 200)
st, hd, b = get("/api/v1/web/hello", tls=False)
check("http on the same port", st == 200 and json.loads(b)["product"] == "mozok")
check("discovery is told the port speaks TLS", found[0][0] == PORT and found[0][1]() is True)
st, hd, b = get(wt.CA_PATH, tls=False)
check("the CA is offered as a certificate file", st == 200 and b.decode() == live.ca_pem() and b.startswith(b"-----BEGIN") and hd["content-type"].startswith("application/x-x509-ca-cert"))
try: get("/", ctx=ssl.create_default_context()); check("a client that does not know the CA refuses", False)
except ssl.SSLCertVerificationError: check("a client that does not know the CA refuses", True)
O = {"Content-Type": "application/json"}
body = lambda: json.dumps({"code": w.new_code("full")["code"], "name": "Tab"})
check("a page from http cannot act on https", get("/api/v1/web/pair", method="POST", body=body(), headers={**O, "Origin": f"http://127.0.0.1:{PORT}"})[0] == 403)
st, hd, b = get("/api/v1/web/pair", method="POST", body=body(), headers={**O, "Origin": f"https://127.0.0.1:{PORT}"})
ck = hd.get("set-cookie", "")
check("paired over TLS: the browser never sends this key in the clear", st == 200 and ck.startswith("__Host-mozok_session=") and "Secure" in ck and "HttpOnly" in ck and "domain" not in ck.lower())
tls_ck = ck.split(";")[0]
check("the key works over TLS", get("/api/v1/web/me", headers={"Cookie": tls_ck})[0] == 200)
check("…and means nothing over http", get("/api/v1/web/me", tls=False, headers={"Cookie": tls_ck})[0] == 401)
st, hd, b = get("/api/v1/web/pair", tls=False, method="POST", body=body(), headers={**O, "Origin": f"http://127.0.0.1:{PORT}"})
old_ck = hd["set-cookie"].split(";")[0]
check("paired over http: as before", st == 200 and old_ck.startswith("mozok_session=") and "Secure" not in hd["set-cookie"])
st, hd, b = get("/api/v1/web/me", headers={"Cookie": old_ck})
check("a device from http stays paired over https, its key untouched while http is allowed", st == 200 and "set-cookie" not in hd)
def ways(): return {s["name"]: s["secure"] for s in w.describe()["sessions"]}
get("/api/v1/web/me", tls=False, headers={"Cookie": old_ck})
check("the window knows who comes without encryption", sorted(map(str, [s["secure"] for s in w.describe()["sessions"]])) == ["False", "True"])

def ws(tls, cookie, origin):
    """Рукостискання WebSocket і перший кадр."""
    s = socket.create_connection(("127.0.0.1", PORT), timeout=8)
    if tls: s = trust().wrap_socket(s, server_hostname="127.0.0.1")
    s.sendall((f"GET /api/v1/events HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
               f"Sec-WebSocket-Key: {base64.b64encode(b'x' * 16).decode()}\r\nOrigin: {origin}\r\nCookie: {cookie}\r\n\r\n").encode())
    got = b""
    while b"\r\n\r\n" not in got or (b" 101 " in got.split(b"\r\n")[0] and len(got.split(b"\r\n\r\n", 1)[1]) < 4):
        d = s.recv(4096)
        if not d: break
        got += d
    return s, got
s1, g1 = ws(True, tls_ck, f"https://127.0.0.1:{PORT}")
check("the live channel over wss", b" 101 " in g1.split(b"\r\n")[0] and b'"type"' in g1)
s0, g0 = ws(False, old_ck, f"http://127.0.0.1:{PORT}")
check("the live channel over ws", b" 101 " in g0.split(b"\r\n")[0])
_, gx = ws(True, tls_ck, f"http://127.0.0.1:{PORT}")
check("…but not for an http page over wss", b" 101 " not in gx.split(b"\r\n")[0])

# чужинці на порту
hang = socket.create_connection(("127.0.0.1", PORT)); half = socket.create_connection(("127.0.0.1", PORT)); half.sendall(b"\x16\x03\x01")
junk = socket.create_connection(("127.0.0.1", PORT), timeout=8); junk.sendall(b"\x16\x03\x01\x00\x05hello-and-more"); 
try: junk.recv(100); alive = True
except OSError: alive = True
check("garbage instead of a handshake does not hurt the port", alive and get("/api/v1/web/hello")[0] == 200)
slow = socket.create_connection(("127.0.0.1", PORT), timeout=8)
sin, sout = ssl.MemoryBIO(), ssl.MemoryBIO(); obj = trust().wrap_bio(sin, sout, server_hostname="127.0.0.1")
done = False
while not done:
    try: obj.do_handshake(); done = True
    except ssl.SSLWantReadError: pass
    for byte in sout.read(): slow.sendall(bytes([byte]))
    if not done: sin.write(slow.recv(65536))
check("a handshake that comes byte by byte", done)
big = "x" * 300000
st, _, _ = get("/api/v1/web/pair", method="POST", body=json.dumps({"code": "0", "pad": big}), headers={**O, "Origin": f"https://127.0.0.1:{PORT}"})
check("a large body over TLS", st in (403, 413))

# ---- HTTP вимкнено ----
loop.call_soon_threadsafe(lambda: http_api.loop_errors(loop, slog))
try: ws(True, "lang=укр; " + tls_ck, f"https://127.0.0.1:{PORT}")
except OSError: pass
check("a foreign cookie that breaks the handshake does not put the key into the log", until(lambda: Rows.rows, 5) and tls_ck.split("=", 1)[1] not in str(Rows.rows))
class Ghost:      # з'єднання, якого давно немає, а сервер його ще чекає: так порт не відкрився власникові (AH-339)
    def shutdown(s): pass
servers[-1].server_state.connections.add(Ghost())
asked = http_api.discovery.start
async def breaks(*a, **k): http_api.discovery.start = asked; raise RuntimeError("discovery")      # перше відкриття зірветься зовсім
http_api.discovery.start = breaks
live.set_plain(False); t0 = time.time()
check("while the old server is closing the window does not say the port is open", until(lambda: not w.listening, 3))
def closed(s):
    s.settimeout(0.2)
    try: return s.recv(4096) == b"" or None
    except TimeoutError: return False
    except OSError: return True
check("open channels are closed within seconds, hanging strangers do not hold the port", until(lambda: closed(s0), 12) and time.time() - t0 < 12)
def up():
    try: return get("/api/v1/web/hello")[0] == 200
    except OSError: return False
check("the port is back", until(lambda: all(up() and not time.sleep(0.4) for _ in range(4))))      # перша відповідь може бути ще від старого сервера
st, hd, b = get("/settings?x=1", tls=False, headers={"Accept": "text/html,*/*", "Cookie": old_ck})
check("a browser is led to https on the same address", st == 307 and hd["location"].startswith(f"https://127.0.0.1:{PORT}/settings") and hd["location"].endswith("?x=1"))
check("everything else is refused in the clear", get("/api/v1/web/me", tls=False, headers={"Cookie": old_ck})[0] == 403
      and get("/mcp", tls=False, method="POST", body="{}", headers=O)[0] == 403 and get("/", tls=False)[0] == 403)
check("an open page learns that it has to move to https", json.loads(get("/api/v1/web/me", tls=False, headers={"Cookie": old_ck})[2])["code"] == "tls_only" and json.loads(get("/api/v1/web/hello")[2])["plain"] is False)
check("…except the introduction and the certificate", get("/api/v1/web/hello", tls=False)[0] == 200 and get(wt.CA_PATH, tls=False)[0] == 200)
check("a plain live channel is refused", b" 101 " not in ws(False, old_ck, f"http://127.0.0.1:{PORT}")[1].split(b"\r\n")[0])
st, hd, b = get("/api/v1/web/me", headers={"Cookie": old_ck})
sc = hd.get("set-cookie", "")
check("a device that used to come in the clear gets a new key", st == 200 and "__Host-mozok_session=" in sc and "Secure" in sc)
fresh = "__Host-mozok_session=" + sc.split("__Host-mozok_session=")[1].split(";")[0]
check("…that works", get("/api/v1/web/me", headers={"Cookie": fresh})[0] == 200 and "set-cookie" not in get("/api/v1/web/me", headers={"Cookie": fresh})[1])
sc2 = get("/api/v1/web/me", headers={"Cookie": fresh + "; " + old_ck})[1].get("set-cookie", "")
check("…and only then the browser is told to forget the old one", sc.count("mozok_session") == 1 and sc2.startswith("mozok_session=") and "Max-Age=0" in sc2)
check("a dead new key does not hide a live old one", get("/api/v1/web/me", headers={"Cookie": "__Host-mozok_session=zzz; " + old_ck})[0] == 200)

# ---- Claude Code й інші програми на BoringSSL: за ім'ям, із файлом сертифіката у змінній ----
import os, shutil, subprocess
bun = shutil.which("bun")
if bun:
    (tmp / "ca.crt").write_bytes(get(wt.CA_PATH)[2])
    def js(h, ca=True):
        env = {**os.environ, **({"NODE_EXTRA_CA_CERTS": str(tmp / "ca.crt")} if ca else {})}
        return subprocess.run([bun, "-e", f"const r = await fetch('https://{h}:{PORT}/api/v1/web/hello'); console.log(r.status)"], capture_output=True, text=True, env=env, timeout=30).stdout.strip()
    check("a BoringSSL client connects by the computer's name", js(host.lower()) == "200")
    check("…and only with the certificate", js(host.lower(), ca=False) != "200")

# ---- повільне сховище не тримає ядра ----
class Slow(Ring):
    def get_password(s, a, b): time.sleep(0.4); return super().get_password(a, b)
wl = wa.WebAccess(log, tmp / "q.json", tmp / "qq.json"); wl.configure(enabled=True); wl.tls = mk("slow", r=Slow())
ct = threading.Thread(target=wl.tls.ensure); ct.start(); time.sleep(0.1); t0 = time.time(); wl.describe(); wl.auth("x"); took = time.time() - t0
check("the window and the requests do not wait for the password store", ct.is_alive() and took < 0.3)
ct.join()

# ---- сервер без TLS ----
live.context = None
check("no certificate: the TLS client is dropped at once, not left waiting", (lambda t: (not up(), time.time() - t < 3))(time.time()) == (True, True))
loop.call_soon_threadsafe(stop.set); th.join(15)
check("the port closes cleanly", not th.is_alive())
for s in (hang, half, junk, slow, s0, s1): s.close()

# ---- пошук ----
sent = []
r = discovery.Responder(8790, lambda: True); r.connection_made(type("T", (), {"sendto": lambda s, d, a: sent.append(json.loads(d))})())
r.datagram_received(discovery.PROBE, ("192.168.1.9", 5))
check("the answer to a search says the port speaks TLS", sent[0]["tls"] is True and sent[0]["port"] == 8790)
print(f"{ok} ok, {fail} fail"); sys.exit(1 if fail else 0)

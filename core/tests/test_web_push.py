"""Сповіщення на телефон (AH-210): шифрування за прикладом із RFC, що кому йде, підписки. Назовні тест не ходить:
замість служби сповіщень — список, замість телефона — власний ключ, яким сповіщення тут же розшифровують."""
import base64, json, logging, pathlib, tempfile, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_guard, seal as sl, web_access as wa, web_push as wp
from aihome_cc.adapters import http_api
from aihome_cc.notifier import Notifier
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from starlette.testclient import TestClient

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
log = logging.getLogger("t"); log.propagate = False
lines = []
class Keep(logging.Handler):
    def emit(s, r): lines.append(r.getMessage())
log.addHandler(Keep()); log.setLevel(logging.INFO)


class Ring:
    def __init__(s): s.d, s.down = {}, False
    def _up(s):
        if s.down: raise RuntimeError("down")
    def get_password(s, a, b): s._up(); return s.d.get((a, b))
    def set_password(s, a, b, v): s._up(); s.d[(a, b)] = v
    def delete_password(s, a, b): s._up(); s.d.pop((a, b), None)

# ---- RFC 8291, додаток A ----
key = ec.derive_private_key(int.from_bytes(wp.unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
made = wp.encrypt(b"When I grow up, I want to be a watermelon",
                  wp.unb64("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"),
                  wp.unb64("BTBZMqHH6r4Tts7J_aSIgg"), wp.unb64("DGv6ra1nlYgDCS1FRnbzlw"), key)
check("the encryption matches the example in RFC 8291", wp.b64(made) ==
      "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


class Phone:
    """Телефон: своя пара ключів, адреса в службі й уміння прочитати надіслане."""
    def __init__(s, end): s.key, s.auth, s.end = ec.generate_private_key(ec.SECP256R1()), b"a" * 16, end
    @property
    def pub(s): return wp._raw(s.key.public_key())
    def sub(s): return {"endpoint": s.end, "expirationTime": None, "keys": {"p256dh": wp.b64(s.pub), "auth": wp.b64(s.auth)}}
    def read(s, body):
        salt, n = body[:16], body[20]; ours = body[21:21 + n]
        kdf = lambda size, sa, info, of: HKDF(hashes.SHA256(), size, sa, info).derive(of)
        ikm = kdf(32, s.auth, b"WebPush: info\0" + s.pub + ours, s.key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ours)))
        out = AESGCM(kdf(16, salt, b"Content-Encoding: aes128gcm\0", ikm)).decrypt(kdf(12, salt, b"Content-Encoding: nonce\0", ikm), body[21 + n:], None)
        assert out[-1:] == b"\x02"
        return json.loads(out[:-1])

now = [1_800_000_000.0]
ring = Ring()
def seal(n="a"): return sl.Seal(None, lambda: ring, "T", home=n)
web = wa.WebAccess(log, tmp / "s.json", tmp / "ss.json", clock=lambda: now[0]); web.configure(True)
def pair(name, level): return web.pair(web.new_code(level)["code"], name, "192.168.1.5")
tok, full = pair("Phone", "full"); tok_a, act = pair("Tablet", "act"); tok_v, view = pair("Kitchen", "view")
approvals, talk, mute, journal = [], [], [None], []
facade = types.SimpleNamespace(web=web, gateway=types.SimpleNamespace(approvals=types.SimpleNamespace(pending=lambda: list(approvals))),
                               chats=types.SimpleNamespace(inbox=lambda: list(talk)), mute_until=lambda: mute[0],
                               journal=types.SimpleNamespace(add=lambda *a, **k: journal.append(a)))
sent, answer = [], [201]
def service(end, body, headers):
    if isinstance(answer[0], Exception): raise answer[0]
    sent.append((end, body, headers)); return answer[0]
def mk(n="a", send=service, f=facade): return wp.WebPush(f, log, seal=seal(n), path=tmp / f"p-{n}.json", send=send, now=lambda: now[0], home=n)
p = mk()
G = "https://fcm.googleapis.com/fcm/send/"
P, A, V = Phone(G + "one"), Phone("https://web.push.apple.com/two"), Phone("https://updates.push.services.mozilla.com/three")
def flush():
    while not p._out.empty(): p.deliver(*p._out.get_nowait())
    got = [(e, {P.end: P, A.end: A, V.end: V}[e].read(b)) for e, b, _h in sent]
    sent.clear(); return got

# ---- підписка ----
p.tick(); p.alert("⚠️ x")
check("nobody asked for notifications: no key, no file, nothing sent", not ring.d and not (tmp / "p-a.json").exists() and p._out.empty())
bad = lambda s: _raises(lambda: p.set(full["id"], s))
def _raises(fn):
    try: fn(); return False
    except wp.PushError: return True
for name, end in {"another site": "https://example.com/x", "the home network": "https://192.168.1.10/x", "plain http": "http://fcm.googleapis.com/x",
                  "another port": "https://fcm.googleapis.com:8443/x", "a name in front": "https://fcm.googleapis.com@evil.example/x",
                  "a lookalike": "https://xfcm.googleapis.com/x", "a lookalike suffix": "https://evilpush.apple.com.example/x",
                  "a backslash": "https://evil.example\\.push.apple.com/x", "a line break": G + "x\r\nHost: evil", "a bad port": "https://fcm.googleapis.com:x/"}.items():
    check(f"an address at {name} is refused", bad({**P.sub(), "endpoint": end}))
check("broken keys are refused", all(bad(s) for s in (None, {}, [], {"endpoint": P.end}, {**P.sub(), "keys": {"p256dh": wp.b64(b"\x04" + b"1" * 64), "auth": wp.b64(P.auth)}},
      {**P.sub(), "keys": {"p256dh": wp.b64(P.pub), "auth": "AA"}}, {**P.sub(), "keys": {"p256dh": "", "auth": ""}}, {**P.sub(), "endpoint": 5})))
check("real services of the four browser makers are accepted", all(wp.clean_sub({**P.sub(), "endpoint": e}) for e in
      (P.end, A.end, V.end, "https://wns2-am3p.notify.windows.com/w/?token=BQ%3d", "https://api.push.apple.com:443/3")))
approvals.append({"id": "old", "actor": "mcp:x", "title": "t", "target": "z"})
check("turning on", p.set(full["id"], P.sub(), "all", True, "en") and not p.set(full["id"], P.sub(), "all", True, "en") and p.on_ids() == {full["id"]})
p.set(act["id"], A.sub(), "all", True, "uk"); p.set(view["id"], V.sub(), "all", True, "en")
check("no private key in the file", len([k for k in ring.d if k[1].startswith("push:")]) == 1 and ring.d[next(k for k in ring.d if k[1].startswith("push:"))] not in (tmp / "p-a.json").read_text())
p.tick(); now[0] += 60; p.tick()
check("what was waiting before is not news", flush() == [])

# ---- запити й ходи ----
approvals[:] = [{"id": "r1", "actor": "mcp:agent", "title": "Перезапустити", "target": "Frigate", "args": {"secret": 1}, "summary": "s3cret"}]
p.tick(); check("a new request waits a little", flush() == [])
now[0] += 9; p.tick(); got = dict(flush())
check("then it goes to devices that may answer it, not to a view-only one", set(got) == {P.end, A.end})
check("in the device's language, without arguments", got[P.end]["title"] == "agent — asks for permission" and got[A.end]["title"] == "agent — просить дозволу"
      and "Frigate" in got[A.end]["body"] and "s3cret" not in json.dumps(got) and got[P.end]["page"] == "inbox" and got[P.end]["tag"] == "approval:r1")
now[0] += 9; p.tick(); check("once", flush() == [])
approvals.append({"id": "r2", "actor": "mcp:agent", "title": "t", "target": "z"}); p.tick(); approvals.pop(); now[0] += 9; p.tick()
check("answered at the computer meanwhile: the phone stays quiet", flush() == [])
talk.append({"id": "ask:c:1", "kind": "ask", "title": "Garden", "tool": "mcp__home__light_on", "input": {}})
talk.append({"id": "ask:c:2", "kind": "ask", "title": "Garden", "tool": "AskUserQuestion", "question": True, "input": {"questions": [{"question": "Which one?"}]}})
talk.append({"id": "ask:c:3", "kind": "ask", "title": "Garden", "plan": True, "text": "Step 1"})
talk.append({"id": "done:c:4", "kind": "done", "title": "Garden", "text": "x" * 900})
p.tick(); now[0] += 9; p.tick(); got = flush()
check("conversations go only to a device of the full level", {e for e, _ in got} == {P.end} and len(got) == 4)
by = {m["tag"]: m for _, m in got}
check("a request, a question, a plan and a finished turn read right", by["ask:c:1"]["body"] == "Garden: home · light_on" and by["ask:c:2"]["body"] == "Garden: Which one?"
      and by["ask:c:3"]["body"] == "Garden: Step 1" and by["done:c:4"]["title"] == "The agent has finished" and len(by["done:c:4"]["body"]) == wp.MAX_TEXT)
p.set(full["id"], P.sub(), "asks", True, "en"); talk[:] = [{"id": "done:c:5", "kind": "failed", "title": "G", "text": ""}, {"id": "ask:c:6", "kind": "ask", "title": "G", "input": {"questions": "x"}, "question": True}]
p.tick(); now[0] += 9; p.tick(); got = flush()
check("requests only: finished turns stay home", [m["tag"] for _, m in got] == ["ask:c:6"])
p.set(full["id"], P.sub(), "all", True, "en"); mute[0] = 0; talk[:] = [{"id": "ask:c:7", "kind": "ask", "title": "G"}]
p.tick(); now[0] += 9; p.tick(); check("muted: nothing", flush() == []); mute[0] = None; now[0] += 9; p.tick(); check("…and it does not come late", flush() == [])
now[0] += 3601; p.tick()
for n in range(30): talk[:] = [{"id": f"done:c:{100 + n}", "kind": "done", "title": "G"}]; p.tick(); now[0] += 9; p.tick()
check("a runaway conversation does not flood the phone", len(flush()) == wp.DONE_CAP)
talk[:] = [{"id": "ask:c:8", "kind": "ask", "title": "G"}]; p.tick(); web.set_level(full["id"], "act") if hasattr(web, "set_level") else web.allow(full["id"], level="act"); now[0] += 9; p.tick()
check("the level is the one of the moment of sending", flush() == [])

# ---- дім ----
note = Notifier(log, types.SimpleNamespace(get=lambda k, d=None: d), lambda: mute[0]); note.also = p.alert
note._send("ha_notify", ("⚠️ • Frigate\n• Another", True)); got = dict(flush())
check("a problem at home goes to every device, also when Telegram is off", set(got) == {P.end, A.end, V.end} and got[V.end]["title"] == "Problem at home" and got[A.end]["title"] == "Проблема в домі"
      and got[V.end]["body"] == "• Frigate\n• Another" and got[V.end]["page"] == "overview")
note._send("ha_notify", ("✅ Відновлено: Frigate", False)); check("resolved too", dict(flush())[V.end]["title"] == "Resolved")
p.set(view["id"], V.sub(), "all", False, "en"); note._send("ha_notify", ("⚠️ x", False)); check("a device may refuse them", V.end not in dict(flush()))
note.also = lambda *a: 1 / 0; note._send("ha_notify", ("x", False)); check("a broken phone channel does not break the main one", "DRY" in lines[-1])

# ---- служба ----
p.test(act["id"]); p.test(act["id"]); p.deliver(*p._out.get_nowait())
check("a test: one in five seconds", p._out.empty() and A.read(sent[0][1])["body"] == "Сповіщення працюють.")
h = sent.pop()[2]; jwt, k = h["Authorization"].removeprefix("vapid t=").split(", k=")
head, claims, sig = jwt.split("."); raw = wp.unb64(sig)
try: ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), wp.unb64(k)).verify(utils.encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")), f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256())); good = True
except Exception: good = False
c = json.loads(wp.unb64(claims))
check("signed for that service only, for less than a day, without the owner's name", good and c["aud"] == "https://web.push.apple.com" and 0 < c["exp"] - now[0] <= 86400 and c["sub"] == wp.CONTACT)
check("the key the page subscribes with is the same", p.view(act["id"])["key"] == k and h["Content-Encoding"] == "aes128gcm" and int(h["TTL"]) > 0)
wp.TRIES = (0, 0, 0); tries = []
def flaky(*a): tries.append(1); return 201 if len(tries) == 3 else 503
p._send = flaky; check("a busy service is asked again", p.deliver(act["id"], b"{}") and len(tries) == 3)
p._send = lambda *a: tries.append(1) or 403; tries.clear(); check("a refusal is not repeated and keeps the subscription", not p.deliver(act["id"], b"{}") and len(tries) == 1 and act["id"] in p.on_ids())
p._send = service; answer[0] = OSError("x"); check("no internet: given up quietly", not p.deliver(act["id"], b"{}")); answer[0] = 410
check("410: the subscription is erased", not p.deliver(act["id"], b"{}") and act["id"] not in p.on_ids()); answer[0] = 201; sent.clear()
check("the device's secret address never gets into the log", not any("/two" in x or "/one" in x for x in lines))
p.set(act["id"], P.sub(), "all", True, "en"); check("one address belongs to one device", p.on_ids() == {act["id"], view["id"]}); p.set(full["id"], P.sub()); p.set(act["id"], A.sub())

# ---- файл, ключ, відкликання ----
q = mk(); q.tick(); check("a restart keeps the subscriptions and the key", q.on_ids() == p.on_ids() and q.view(full["id"])["key"] == k)
p._queue(view["id"], "t", "b", "inbox", "t"); web.revoke(view["id"]); p.deliver(*p._out.get_nowait()); check("revoked: even what was queued does not go", not sent)
p.tick(); check("…and the subscription is erased from the disk", view["id"] not in p.on_ids() and view["id"] not in (tmp / "p-a.json").read_text())
web.configure(False); p.alert("⚠️ x"); check("access switched off: nothing goes, the subscriptions wait", p._out.empty() and full["id"] in p.on_ids()); web.configure(True)
f = tmp / "p-a.json"; good_file = f.read_bytes(); d = json.loads(good_file); d[full["id"]]["endpoint"] = G + "thief"; f.write_text(json.dumps(d))
q = mk(); q.tick(); check("a file changed by someone else is not used", q.on_ids() == set() and q.view(full["id"])["on"] is False); f.write_bytes(good_file)
(tmp / "p-new.json").write_bytes(good_file); q = mk("new"); q.tick(); check("a planted file where there was none is not used", q.on_ids() == set())
ring.down = True; q = mk(); q.tick(); check("the password store is silent: no notifications, a clear refusal", q.on_ids() == set() and _raises(lambda: q.view(full["id"])))
ring.down = False; q.tick(); check("…and everything is back with it", q.on_ids() == {full["id"], act["id"]})
for u in [u for u in ring.d if u[1].startswith("push:")]: del ring.d[u]
q = mk(); q.tick(); check("the key is lost: subscriptions made for it are dropped", q.on_ids() == set() and q.view(full["id"])["key"] != k)
check("agents may not read the file", "web_push" in agent_guard.STATE_FILES)

# ---- мережевий порт ----
facade.push = p = mk("h"); facade.agents_on = True
app = TestClient(http_api.build_app(facade, "x" * 40, lan=True), base_url="http://192.168.1.2:8788", client=("192.168.1.5", 5000))
U = "/api/v1/web/push"; C = {"Cookie": f"{http_api.COOKIE}={tok_v}"}; tok2, s2 = pair("Second", "view"); C2 = {"Cookie": f"{http_api.COOKIE}={tok2}"}
check("no pairing, no notifications", app.get(U).status_code == 401 and app.post(U, json={"sub": P.sub()}).status_code == 401 and app.get(U, headers=C).status_code == 401)
r = app.post(U, json={"sub": P.sub(), "what": "all", "alerts": True}, headers={**C2, "Accept-Language": "en"})
check("a paired device of any level turns on its own", r.status_code == 200 and r.json()["on"] is True and P.end not in r.text and journal[-1][:2] == ("web:Second", "web.push"))
check("bad bodies are refused in the device's language", app.post(U, content=b"[1]", headers=C2).status_code == 400 and app.post(U, content=b"x" * 9000, headers=C2).status_code == 413
      and "does not understand" in app.post(U, json={"sub": {}}, headers={**C2, "Accept-Language": "en"}).json()["error"])
check("another site cannot do it for the device", app.post(U, json={"off": True}, headers={**C2, "Origin": "http://evil.example"}).status_code == 403 and p.on_ids() == {s2["id"]})
n = len(journal); web.push_ids = p.on_ids
check("the owner sees which devices get them", [s["push"] for s in web.describe()["sessions"] if s["id"] == s2["id"]] == [True])
check("turning off", app.post(U, json={"off": True}, headers=C2).json()["on"] is False and p.on_ids() == set() and len(journal) == n + 1)
check("the computer's own port has no such path", TestClient(http_api.build_app(facade, "x" * 40), base_url="http://127.0.0.1:8787", client=("127.0.0.1", 1)).get(U, headers={"Authorization": "Bearer " + "x" * 40}).status_code == 404)

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

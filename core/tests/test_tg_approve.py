"""Схвалення з Telegram (AH-170): хто натиснув, що було в повідомленні, коли кнопки мертві. Telegram і сховище — заступники."""
import json, logging, pathlib, re, tempfile, types
import _env  # noqa: F401
from aihome_cc import agent_gateway as g, approvals as aq, agent_guard, i18n, tg_approve as ta
from aihome_cc.actions import ORIGIN
from aihome_cc.seal import Seal
from aihome_cc.telegram import TelegramError

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

now = [1_800_000_000.0]
TOKEN, OTHER, OWNER = "123456789:" + "A" * 35, "987654321:" + "B" * 35, 77001122
class Telegram:
    lose = False
    def __init__(self): self.calls, self.updates, self.sent, self.fail, self.n = [], [], {}, {}, 0
    def __call__(self, token, method, params=None, timeout=20):
        self.calls.append((method, params)); p = params or {}
        if method in self.fail: raise self.fail[method]
        if method == "getMe": return {"result": {"username": "ok_bot"}}
        if method == "getUpdates":
            out = [u for u in self.updates if u["update_id"] >= int(p.get("offset") or 0)]
            if int(p.get("offset") or 0) < 0: out = self.updates[-1:]
            return {"result": ([u for u in out if "message" in u] if "callback" not in p["allowed_updates"] else out)[:100]}
        if method == "sendMessage":
            self.n += 1; self.sent[self.n] = {"text": p["text"].strip(), "kb": json.loads(p.get("reply_markup") or "{}").get("inline_keyboard"), "chat": p["chat_id"]}
            return {"result": {"message_id": self.n, "text": p["text"].strip(), "link_preview_options": {"is_disabled": True}, "reply_markup": json.loads(p.get("reply_markup") or "{}")}}
        if method == "editMessageText" and p["text"] == self.sent[p["message_id"]]["text"] and p.get("reply_markup"): raise TelegramError("Bad Request: message is not modified", 400)
        if method == "editMessageText": self.sent[p["message_id"]].update(text=p["text"], kb=json.loads(p.get("reply_markup") or "{}").get("inline_keyboard"))
        if method == "editMessageText" and self.lose: self.lose = False; raise TelegramError("timeout")
        if method == "editMessageReplyMarkup": self.sent[p["message_id"]].update(kb=None)
        if method == "editMessageText": return {"result": {"message_id": p["message_id"], "text": p["text"], "link_preview_options": {"is_disabled": True}, "reply_markup": json.loads(p.get("reply_markup") or "{}")}}
        return {"result": True}
    def of(self, m): return [c for c in self.calls if c[0] == m]
    def press(self, mid, verdict, /, **k):
        m = self.sent[mid]; self.updates.append({"update_id": len(self.updates) + 1, "callback_query": {"id": "q", "from": {"id": k.get("who", OWNER), "is_bot": False}, "data": k.get("data") or next(b["callback_data"] for b in k.get("kb", m["kb"])[0] if b["callback_data"].endswith(verdict)),
            "message": {"message_id": k.get("mid", mid), "text": k.get("text", m["text"]), "link_preview_options": {"is_disabled": True}, "reply_markup": {"inline_keyboard": k.get("kb", m["kb"])}, **k.get("extra", {}), "chat": {"id": k.get("chat", OWNER), "type": k.get("type", "private")}}}})
class Ring:
    def __init__(self): self.d = {}
    def get_password(self, s, a): return self.d.get((s, a))
    def set_password(self, s, a, v): self.d[(s, a)] = v
    def delete_password(self, s, a): del self.d[(s, a)]
    def get_keyring(self): return self
d = pathlib.Path(tempfile.mkdtemp()); tg, ring, ran, jr, lost = Telegram(), Ring(), [], [], []
seal = Seal(logging.getLogger("t"), keyring_fn=lambda: ring, home=d)
ap = g.Approvals(d / "approvals.json", now=lambda: now[0])
class Gw:
    approvals = ap; boom = None
    def notify_lost(self, rec): lost.append(rec["id"])
    def decide(self, rid, approve, by):
        rec = ap.decide(rid, approve, by)
        if not approve: return rec
        ran.append((rid, by, ORIGIN.get()))
        if self.boom: return ap.finish(rid, False, self.boom)
        return ap.finish(rid, True, "Готово")
fac = types.SimpleNamespace(gateway=Gw(), journal=types.SimpleNamespace(add=lambda *a: jr.append(a)), assistant=types.SimpleNamespace(token=lambda: OTHER))
queue = []
new = lambda: ta.TgApprove(fac, logging.getLogger("t"), seal=seal, state=d / "tg.json", opened=d / "open.json", api=tg, kr=lambda: ring, now=lambda: now[0], spawn=lambda fn, *a: queue.append((fn, a)))      # noqa: E731
def run():
    while queue: fn, a = queue.pop(0); fn(*a)
def ask(n, summary="Опис", wait=61, fx=("Згасне світло",)):
    mark = ORIGIN.set({"chat": "chat1"})      # просить розмова, як _FromChat
    try: rec, _ = ap.request("mcp:Помічник", "action_run", {"n": n}, "Перезапустити", f"Служба {n}", summary, "confirm")
    finally: ORIGIN.reset(mark)
    ap.note(rec["id"], effects=[{"note": x} for x in fx]); now[0] += wait; return rec["id"]
def refused(fn, *a, part=""):
    try: fn(*a); return False
    except TelegramError as e: return part in str(e)
logging.disable(logging.CRITICAL)

# ---- під'єднання ----
e = new(); check("nothing is set: no calls to Telegram", e.tick() == {} and not tg.calls and e.describe()["configured"] is False and not e.error)
check("the assistant's own bot is refused", refused(e.set, {"token": OTHER}, "ui", part="помічника") and not tg.calls)
tg.fail["getUpdates"] = TelegramError("x", 409); check("a bot somebody else listens to is refused at once", refused(e.set, {"token": TOKEN}, "ui", part="окремого бота") and e.describe()["pair"] is None); tg.fail.clear()
v = e.set({"token": TOKEN}, "ui"); code = v["pair"]["code"]
check("the code is shown; the token is nowhere in the answer", re.fullmatch(r"\d{6}", code) and TOKEN not in json.dumps(v))
say = lambda text, typ="private", cid=OWNER: tg.updates.append({"update_id": len(tg.updates) + 1, "message": {"text": text, "date": now[0], "chat": {"id": cid, "type": typ, "first_name": "Власник"}}})      # noqa: E731
say("000000" if code != "000000" else "111111"); say(code, "group", -100123); check("a wrong code or a group is not the owner", e.set({}, "ui")["pair"]["found"] is None and refused(e.set, {"save": True}, "ui"))
say(code); check("the right code in a private chat", e.set({}, "ui")["pair"]["found"] == f"Власник (id {OWNER})")
v = e.set({"save": True}, "ui"); check("connected: the token is in the vault, not in the file", v["enabled"] and v["owner"] == "Власник" and v["delay"] == 60 and ring.d[("Mozok", "approvals-bot-token")] == TOKEN and TOKEN not in (d / "tg.json").read_text("utf-8"))
check("…and nowhere in the journal", TOKEN not in json.dumps(jr, ensure_ascii=False) and jr[-1][1] == "approvals.telegram")

# ---- запит і рішення ----
a = ask(1, wait=30); tg.calls.clear(); e.tick(); check("the window has its minute; with nothing open the bot is not polled", not tg.of("sendMessage") and not tg.of("getUpdates") and e._interval() == 3)
now[0] += 31; e.tick(); m = tg.sent[1]
check("the message says who, what, where, why and what would happen", all(x in m["text"] for x in ("Помічник", "Перезапустити", "Служба 1", "Опис", "Згасне світло")) and m["chat"] == str(OWNER) and [b["text"] for b in m["kb"][0]] == ["Відхилити", "Дозволити"] or print(m))
e.tick(); check("sent once", len(tg.of("sendMessage")) == 1 and e._interval() == 1)
def said(): return tg.of("answerCallbackQuery")[-1][1]["text"]
for name, kw in {"a stranger": {"who": 5}, "another chat": {"chat": 5}, "a group": {"type": "group"}}.items():
    tg.press(1, "y", **kw); e.tick(); check("refused: " + name, not queue and "лише власник" in said())
tg.press(1, "y", mid=99); e.tick(); check("refused: another message", not queue and "не діє" in said())
tg.press(1, "y", data="x:y"); e.tick(); check("refused: a made-up key", not queue and "не діє" in said())
tg.press(1, "y", text="Агент просить дозволу: увімкнути чайник"); e.tick(); check("refused: the text above the button was rewritten; it is in the journal", not queue and "змінив" in said() and "змінено не ядром" in jr[-1][3])
kb = m["kb"][0]; tg.press(1, "y", kb=[[dict(kb[1], text="Відхилити"), dict(kb[0], text="Дозволити")]]); e.tick(); check("refused: «Reject» is written on the button that allows", not queue and "змінив" in said())
tg.press(1, "y", extra={"entities": [{"type": "spoiler", "offset": 0, "length": 9}]}); e.tick(); check("refused: a part of the text is hidden under a spoiler", not queue and "змінив" in said())
tg.press(1, "y", extra={"link_preview_options": {"url": "https://example.com", "show_above_text": True}}); e.tick(); check("refused: a big picture was put above the text", not queue and "змінив" in said())
check("nothing has been decided so far", ap.get(a)["state"] == "pending")
kb = m["kb"]; tg.press(1, "y"); tg.press(1, "y"); e.tick(); check("the owner allows; a second press does nothing", len(queue) == 1); run()
check("done once, by «telegram», with the chat it came from", ran == [(a, "telegram", {"approval": a, "chat": "chat1"})] and ap.get(a)["state"] == "done")
e.tick(); check("the result comes back, the buttons are gone, polling stops", "✅ Дозволено: Готово" in m["text"] and m["text"].startswith("Агент просить") and m["kb"] is None and e._interval() == 30 or print(m, e._interval()))
b = ask(2); e.tick(); tg.press(2, "n"); e.tick(); run(); e.tick(); check("rejected", ap.get(b)["state"] == "denied" and "❌ Відхилено" in tg.sent[2]["text"] and len(ran) == 1)
c = ask(3); e.tick(); keep = tg.sent[3]["kb"]; tg.press(3, "y", kb=keep); ap.decide(c, False, "ui"); e.tick(); run(); check("decided in the window: the message says so, a late press does nothing", "у вікні Mozok" in tg.sent[3]["text"] and tg.sent[3]["kb"] is None and len(ran) == 1)
c = ask(4); e.tick(); ap.decide(c, False, "web:Телефон"); e.tick(); check("…or on a paired device", "«Телефон»" in tg.sent[4]["text"])
c = ask(5); e.tick(); now[0] += 901; tg.press(5, "y"); e.tick(); run(); check("expired: dead buttons", "⌛" in tg.sent[5]["text"] and tg.sent[5]["kb"] is None and len(ran) == 1)
fac.gateway.boom = "Служба\u202e не відповіла"; c = ask(6); e.tick(); tg.press(6, "y"); e.tick(); run(); e.tick(); check("a failure is told as a failure", "⚠️ Дозволено, але не вдалося: Служба� не відповіла" in tg.sent[6]["text"]); fac.gateway.boom = None

# ---- текст ----
c = ask(7, "Рядок\u202eнавпаки\u200b\x07"); e.tick(); check("what cannot be seen is shown as a mark", tg.sent[7]["text"].count("�") == 3); ap.decide(c, False, "ui")
c = ask(8, "х" * 3600); e.tick(); m = tg.sent[8]; check("a request that does not fit cannot be allowed here", len(m["kb"][0]) == 1 and "задовгий" in m["text"] and len(m["text"]) < 4096)
tg.press(8, "y", data=m["kb"][0][0]["callback_data"][:-1] + "y"); e.tick(); check("…not even with a forged verdict", not queue and ap.get(c)["state"] == "pending"); ap.decide(c, False, "ui")
c = ask(9, "😀" * 1800); e.tick(); check("the limit is in Telegram's units", len(tg.sent[9]["kb"][0]) == 1); ap.decide(c, False, "ui")
c = ask(10, fx=()); e.tick(); check("a request without consequences goes too", "Якщо дозволити" not in tg.sent[10]["text"]); e.tick()

# ---- перезапуск ядра ----
e = new(); check("settings survive a restart", e.on and e.describe()["bot"] == "@ok_bot"); e.tick()
check("old buttons go dead, the request that still waits comes again", tg.sent[10]["kb"] is None and tg.sent[11]["kb"] and "Служба 10" in tg.sent[11]["text"])
tg.press(10, "y", kb=[[{"callback_data": "old:y"}]]); e.tick(); check("a press on the old message", not queue and "не діє" in said())

# ---- збої ----
tg.fail["getUpdates"] = TelegramError("Немає зв'язку з Telegram (URLError)."); e.tick(); n = len(tg.calls); e.tick()
check("no network: said, and not hammered", "Немає зв'язку" in e.describe()["error"] and len(tg.calls) == n); tg.fail["getUpdates"] = TelegramError("y", 409); now[0] += 61; e.tick()
check("somebody else took the bot over: said in plain words", "окремого бота" in e.describe()["error"]); tg.fail.clear(); now[0] += 61; e.tick(); check("…and it goes away", e.describe()["error"] == "")
ap.decide(c, False, "ui"); e.tick(); tg.fail["sendMessage"] = TelegramError("bad", 400); c1 = ask(11); e.tick(); tg.fail.clear(); c2 = ask(12); e.tick()
check("one message Telegram refuses does not stop the next, and the card says so", "не прийняв" in e.error and lost[-1:] == [c1] and any("Служба 12" in x["text"] for x in tg.sent.values()) and not any("Служба 11" in x["text"] for x in tg.sent.values()))
tg.fail["editMessageText"] = TelegramError("deleted", 400); ap.decide(c2, False, "ui"); e.tick(); check("a message the owner deleted is let go", not e._open and "deleted" not in e.error); tg.fail.clear(); ap.decide(c1, False, "ui")

now[0] += 61; e.tick(); check("the error goes when the request does", e.healthy)
tg.fail["sendMessage"] = TelegramError("Telegram відповів помилкою 400: Bad Request: chat not found", 400); c = ask(20); e.tick(); e.tick()
check("the chat is gone: an error, and the request goes the usual way, once", "chat not found" in e.error and not e.healthy and lost.count(c) == 1); tg.fail.clear(); now[0] += 61; e.tick(); ap.decide(c, False, "ui"); e.tick()
tg.updates.append({"update_id": 5, "message": {}}); check("nothing is open: the read place is let go (after a quiet week Telegram counts anew)", e._offset == 0)
keep, tg.updates = tg.updates, []; c = ask(21); e.tick(); mid = max(tg.sent); tg.press(mid, "n"); e.tick(); run(); check("…so a low number still counts", ap.get(c)["state"] == "denied"); tg.updates = keep; e.tick()
c = ask(22, fx=()); ap._items[-1].pop("effects"); e.tick(); mid = max(tg.sent); was = dict(tg.sent[mid]); ap.note(c, effects=[{"note": "Вимкне 12 ламп"}]); tg.press(mid, "y"); tg.updates[-1]["update_id"] = 900; e.tick()
check("consequences that come later are added; a press on the older text asks to read again", "12 ламп" in tg.sent[mid]["text"] and tg.sent[mid]["kb"] and not queue and "ще раз" in said())
save, ap._save = ap._save, lambda: (_ for _ in ()).throw(OSError("busy")); tg.press(mid, "y"); tg.updates[-1]["update_id"] = 901; e.tick(); run(); ap._save = save
check("the decision did not reach the disk: still waiting, the owner is told, nothing ran", ap.get(c)["state"] == "pending" and "ще раз" in tg.sent[max(tg.sent)]["text"] and not any(x[0] == c for x in ran))
tg.press(mid, "y"); tg.updates[-1]["update_id"] = 902; e.tick(); run(); check("…and the second press works", ap.get(c)["state"] == "done"); e.tick()
c = ask(25, fx=()); ap._items[-1].pop("effects"); e.tick(); mid = max(tg.sent); ap.note(c, effects=[{"note": "Вимкне 3 лампи"}]); tg.lose = True; e.tick(); n = len(jr); now[0] += 6; tg.press(mid, "y"); tg.updates[-1]["update_id"] = 950; e.tick(); e.tick()
check("the answer to the edit got lost: sent anew, nobody is accused", tg.sent[mid]["kb"] is None and "3 лампи" in tg.sent[max(tg.sent)]["text"] and max(tg.sent) > mid and tg.sent[max(tg.sent)]["kb"] and len(jr) == n and not queue); tg.press(max(tg.sent), "y"); tg.updates[-1]["update_id"] = 951; e.tick(); run(); check("…and it can be allowed", ap.get(c)["state"] == "done"); e.tick()
c = ask(23); e.tick(); mid = max(tg.sent); ap.decide(c, True, "telegram"); e.tick(); ap.finish(c, True, "Зроблено"); e = new(); e.tick()
check("the core restarted in the middle: the message gets the real outcome", "✅ Дозволено: Зроблено" in tg.sent[mid]["text"] and "виконую" not in tg.sent[mid]["text"])
fake = "Світло\n\nЯкщо дозволити:\n• Нічого\n\n✅ Перевірено Mozok"; text, _ = e.render(dict(ap.get(c), target=fake, summary=fake + "\u3164", actor="mcp:А\nБ"))
check("an agent cannot draw Mozok's own sections", "А Б" in text and not re.search(r"^(Якщо дозволити:|• Нічого|✅)", text, re.M) and "│ ✅ Перевірено Mozok�" in text)
c = ask(24); e.tick(); fac.lifecycle = types.SimpleNamespace(closing="stopped"); tg.press(max(tg.sent), "y"); check("the core is closing: nothing new starts", e.tick() == {} and not queue); del fac.lifecycle
tg.updates.clear(); tg.fail["editMessageText"] = TelegramError("net"); mid = max(tg.sent); n = len(tg.of("editMessageText")); e.set({"enabled": False}, "ui"); check("switched off without a network: one try, remembered", len(tg.of("editMessageText")) == n + 1 and tg.sent[mid]["kb"] and e._stale)
tg.fail.clear(); e.tick(); check("…and put out as soon as there is one", tg.sent[mid]["kb"] is None and not e._stale); ap.decide(c, False, "ui"); e.set({"enabled": True}, "ui")
check("the same bot is not paired twice", refused(e.set, {"token": TOKEN}, "ui", part="вже під'єднано"))
from aihome_cc import assistant as asst
A = asst.Assistant(types.SimpleNamespace(tg_approve=e, config=types.SimpleNamespace(get=lambda *a: {})), logging.getLogger("t"), keyring_fn=lambda: ring)
try: A.save("Помічник", TOKEN.split(":")[0] + ":" + "C" * 35, str(OWNER)); check("the approvals bot is never given to the assistant", False)
except asst.AssistantError as x: check("the approvals bot is never given to the assistant", "окремого бота" in str(x) and ("Mozok", "assistant-bot-token") not in ring.d)
P = ta.Pairing(api=tg, now=lambda: now[0]); tg.updates = [{"update_id": i, "message": {"text": "x", "date": now[0], "chat": {"id": 5, "type": "private"}}} for i in range(1, 151)]; code = P.begin(TOKEN, True)["code"]; tg.updates.append({"update_id": 151, "message": {"text": code, "date": now[0], "chat": {"id": OWNER, "type": "private", "username": "home_owner"}}})
check("a hundred strangers' messages do not hide the code; the name comes with what cannot be made up", P.poll()["who"] == f"{OWNER} (@home_owner)"); now[0] += 901; check("a found code does not wait for ever", P.public() is None); tg.updates = []

# ---- налаштування ----
check("a delay outside the list, an empty change", e.set({"delay": 300}, "ui")["delay"] == 300 and refused(e.set, {"delay": 7}, "ui"))
e.set({"delay": 0}, "ui"); c = ask(13, wait=0); e.tick(); last = max(tg.sent); check("at once means at once", "Служба 13" in tg.sent[last]["text"])
e.set({"enabled": False}, "ui"); check("switched off: open buttons die with it", tg.sent[last]["kb"] is None and e.tick() == {} and not e.on); e.set({"enabled": True}, "ui"); ap.decide(c, False, "ui")
e.set({"test": True}, "ui"); check("a test message", "зв'язок є" in tg.sent[max(tg.sent)]["text"])
raw = json.loads((d / "tg.json").read_text("utf-8")); (d / "tg.json").write_text(json.dumps(dict(raw, chat="666")), encoding="utf-8"); x = new()
check("the owner replaced in the file by somebody else: it does not work and says so", not x.on and "не через Mozok" in x.describe()["error"] and x.tick() == {})
check("…and cannot be switched on again without the bot", refused(x.set, {"enabled": True}, "ui"))
(d / "tg.json").write_text("{", encoding="utf-8"); check("a damaged file or a deleted one is not «never connected»", "не через Mozok" in new().describe()["error"] and ((d / "tg.json").unlink(), "не через Mozok" in new().describe()["error"])[1])
(d / "tg.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8"); e = new(); rm, ring.delete_password = ring.delete_password, lambda *a: (_ for _ in ()).throw(RuntimeError()); check("a token that would not go is not called gone", refused(e.set, {"remove": True}, "ui", part="лишився")); ring.delete_password = rm; e.set({"remove": True}, "ui"); check("disconnected: no token, no owner", not e.on and ("Mozok", "approvals-bot-token") not in ring.d and not new().describe()["configured"] and not new().changed)
check("agents cannot write either file", all(agent_guard.blocked({"file_path": str(ta.paths.STATE / n)}, str(ta.paths.STATE)) for n in ("tg_approve.json", "tg_approve_open.json")))

# ---- англійською ----
e._conf = {"lang": "en", "chat": "1"}; text, _ = e.render(dict(ap.get(c), title="Відхилити", target="x", summary="", effects=[]))
# ---- сховище паролів мовчало на старті ядра (AH-310) ----
class Lazy:
    """Печатка, що відповідає не одразу."""
    def __init__(self): self.say, self.asked = "off", 0
    def check(self, name, payload): self.asked += 1; return self.say
    def missing(self, name): return False
home, lazy = pathlib.Path(tempfile.mkdtemp()), Lazy(); (home / "tg.json").write_text(json.dumps({"enabled": True, "chat": OWNER, "name": "Власник", "bot": "@b", "delay": 0, "lang": "uk"}), encoding="utf-8")
late = lambda: ta.TgApprove(fac, logging.getLogger("t"), seal=lazy, state=home / "tg.json", opened=home / "open.json", api=tg, kr=lambda: ring, now=lambda: now[0], spawn=lambda fn, *a: None)      # noqa: E731
ring.d.setdefault(("Mozok", "approvals-bot-token"), TOKEN); e = late(); e.tick(); e.tick()
check("the vault is silent at the start: not in force, and it is not asked at every pass", not e.on and e.describe()["error"] == ta.NO_VAULT and lazy.asked == 1)
now[0] += ta.AGAIN; e.tick(); check("…asked again in a minute", lazy.asked == 2 and not e.on); lazy.say = "ok"; e.tick(); check("…not sooner", not e.on)
rid = ask(77, wait=0); now[0] += ta.AGAIN; n0 = len(tg.of("sendMessage")); e.tick()
check("the vault answers: approvals work without a restart, the waiting request goes out", e.on and e.describe()["error"] == "" and len(tg.of("sendMessage")) > n0 and lazy.asked == 3)
now[0] += 600; e.tick(); check("…and nobody asks it any more", lazy.asked == 3); ap.decide(rid, False, "ui")
lazy.say = "bad"; e = late(); lazy.say = "ok"; now[0] += 600; e.tick(); check("a broken seal is not read again: a person decides", not e.on and e.describe()["error"] == ta.CHANGED)
lazy.say = "off"; e = late(); lazy.say = "ok"; e.pair.public = lambda: {"bot": "@b"}; now[0] += ta.AGAIN; e.tick(); check("a bot is being paired: approvals do not wake up and take its code", not e.on)
del e.pair.public; r1 = ask(78, wait=0); e.tick(); check("…they do after it; what was already told is not told again", e.on and r1 in e.told); ap.decide(r1, False, "ui")
lazy.say = "off"; e = late(); real = e._file; e._file = home; now[0] += ta.AGAIN; e.tick(); a = e.changed; e._file = real; lazy.say = "ok"; now[0] += ta.AGAIN; e.tick(); check("a file busy for a moment does not end the wait", a == ta.NO_VAULT and e.on)
lazy.say = "off"; e = late(); lazy.say = "bad"; now[0] += ta.AGAIN; e.tick(); check("the vault answers that the file was changed", not e.on and e.describe()["error"] == ta.CHANGED)

src = pathlib.Path(ta.__file__).read_text(encoding="utf-8"); own = [*ta.OUTCOME.values(), ta.CHANGED, ta.BUSY, ta.TAKEN, ta.NO_VAULT, ta.REFUSED, ta.SAME, ta.LEFT, ta.DEAD, aq.DECIDE_FAILED, *re.findall(r'(?:_tr|\btr|TelegramError|_strip)\("([^"]+)"', src), *re.findall(r'return "([^"]+)"', src), *(x[3] for x in jr)]
left = [x for x in own if re.search("[а-яіїєґ]", re.sub("«.*?»|“.*?”", "", i18n.tr(x, "en")), re.I)]; check("everything has an English form", not left and not re.search("[а-яіїєґ]", text.replace("Помічник", ""), re.I) or print(left, text))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

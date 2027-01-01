"""AH-351: запити помічника з кнопками в тому ж чаті Telegram: чиї запити, хто вирішує, що буває, коли помічника зупинили."""
import json, logging, pathlib, tempfile, threading, time, types
import _env  # noqa: F401
from aihome_cc import assistant as A, agent_gateway as g, agent_roles, assistant_asks as aa, assistant_chat as T, i18n, tg_approve as ta
from aihome_cc.seal import Seal
from aihome_cc.telegram import TelegramError

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    print("  ok " if cond else "FAIL", name, "" if cond else extra)
logging.disable(logging.CRITICAL)
log = logging.getLogger("t")
d = pathlib.Path(tempfile.mkdtemp())
now = [1_800_000_000.0]
TOK, NEWTOK, OWNER = "123456789:" + "A" * 35, "222222222:" + "C" * 35, "77001122"

class Telegram:
    def __init__(self): self.sent, self.said, self.calls, self.box, self.fail = {}, [], [], [], {}
    def __call__(self, token, method, params=None, timeout=20):
        p = params or {}; self.calls.append((token, method, p))
        if method in self.fail: raise self.fail[method]
        if method == "getUpdates": out, self.box = self.box, []; return {"result": out}
        kb = json.loads(p.get("reply_markup") or "{}")
        if method == "sendMessage":
            n = len(self.said) + 1; self.said.append(p["text"]); self.sent[n] = {"text": p["text"], "kb": kb.get("inline_keyboard"), "chat": p["chat_id"]}
        elif method == "editMessageText": n = p["message_id"]; self.sent[n].update(text=p["text"], kb=kb.get("inline_keyboard"))
        elif method == "editMessageReplyMarkup": self.sent[p["message_id"]]["kb"] = None; return {"result": True}
        else: return {"result": True}
        return {"result": {"message_id": n, "text": p["text"], "link_preview_options": {"is_disabled": True}, "reply_markup": kb}}
    def press(self, n, code="y", who=OWNER, **kw):
        m = self.sent[n]; data = next((b["callback_data"] for r in m["kb"] or [] for b in r if b["callback_data"].endswith(":" + code)), "x:y")
        return {"id": "q", "from": {"id": int(who)}, "data": data, "message": {"message_id": n, "text": m["text"], "link_preview_options": {"is_disabled": True},
                "reply_markup": {"inline_keyboard": m["kb"]}, "chat": {"id": int(who), "type": "private"}, **kw}}
tg = Telegram()
ap = g.Approvals(d / "ap.json", now=lambda: now[0])
ran = []
class Gw:
    approvals = ap
    def notify_lost(self, rec): pass
    def decide(self, rid, yes, by):
        rec = ap.decide(rid, yes, by)
        if yes: ran.append((rid, by)); return ap.finish(rid, True, "Готово")
        return rec
conf = {"enabled": True, "owner": OWNER, "name": "Помічник", "via": "chat", "chat": "c1"}
paused, token, mute = [False], [TOK], [False]
cfg = types.SimpleNamespace(get=lambda k, dflt=None: conf if k == "assistant" else "uk" if k == "ui.lang" else dflt)
chat = types.SimpleNamespace(meta={"id": "c1", "role": "assistant", "title": "Помічник"}, events=[{"kind": "user", "by": "telegram"}], pending={}, lock=__import__("threading").RLock())
fac = types.SimpleNamespace(gateway=Gw(), config=cfg, journal=types.SimpleNamespace(add=lambda *a: None), agents=types.SimpleNamespace(jarvis_paused=lambda: paused[0]),
                            chats=types.SimpleNamespace(chats={"c1": chat}))
talk = T.TgTalk(fac, log, api=tg, state=d / "s.json", folder=d)
sealed = ["ok"]
helper = types.SimpleNamespace(log=log, sealed=lambda: sealed[0], _pairing=lambda: False, lights=lambda: conf.get("lights") is not False, conf=lambda: conf, via=lambda: conf["via"], token=lambda: None if mute[0] else token[0], talk=talk)
fac.assistant = helper
talk._gen, talk._token, talk._owner = 1, TOK, OWNER      # слухає
queue = []
def make(): return aa.AssistantAsks(fac, log, helper, opened=d / "o.json", api=tg, now=lambda: now[0], spawn=lambda fn, *a: queue.append((fn, a)))
def run():
    while queue: fn, a = queue.pop(0); fn(*a)
def ask(n, origin="c1"):
    mark = g.ORIGIN.set({"chat": origin})
    try: rec, _ = ap.request("mcp:Codex", "action_run", {"n": n}, "Виконати в Home Assistant", f"Лампа {n}", "", "confirm")
    finally: g.ORIGIN.reset(mark)
    return ap.note(rec["id"], effects=[])
state = lambda r: ap.get(r["id"])["state"]
check("the role of the test chat is the assistant's", agent_roles.role_of(chat.meta) == "assistant" and talk.chat_id() == "c1")

e = helper.asks = talk.asks = make()
mine, other = ask(1), ask(2, "c9")
e.tick()
check("its own request comes at once, with both buttons", len(tg.said) == 1 and "Лампа 1" in tg.said[0] and [b["text"] for b in tg.sent[1]["kb"][-1]] == ["Відхилити", "Дозволити"], tg.said)
check("another agent's request does not come here", e.takes(mine) and not e.takes(other))
check("no second listener of the bot", not any(m == "getUpdates" for _t, m, _p in tg.calls))

# ---- окремий бот схвалень мовчить про те, що показав помічник ----
sep = ta.TgApprove(fac, log, seal=None, state=d / "tg.json", opened=d / "o2.json", api=tg, now=lambda: now[0])
check("the separate bot leaves this request to the assistant and keeps the other", sep._pending_ids() == [other["id"]])

# ---- натискання ----
e.pressed(TOK, tg.press(1, who="666")); run()
check("a stranger decides nothing", state(mine) == "pending" and not ran)
e.pressed(NEWTOK, tg.press(1)); run()
check("a press that came through another bot decides nothing", state(mine) == "pending")
e.pressed(TOK, tg.press(1, text="Увімкнути щось інше")); run()
check("a changed message cannot be allowed", state(mine) == "pending")
tg.box = [{"update_id": 7, "callback_query": tg.press(1)}]
stop = talk._mine; talk._mine = lambda gen, left=[2]: (left.__setitem__(0, left[0] - 1), left[0] >= 0)[1]
talk._loop(1); talk._mine = stop; run()
check("the assistant's own listener brings the press, and the action runs once", state(mine) == "done" and ran == [(mine["id"], "telegram")], (state(mine), ran))
check("it asks Telegram for presses too", any(m == "getUpdates" and "callback_query" in p["allowed_updates"] and '"message"' in p["allowed_updates"] for _t, m, p in tg.calls))
e.tick()
check("the message tells the outcome, buttons are gone", "✅ Дозволено: Готово" in tg.sent[1]["text"] and not tg.sent[1]["kb"], tg.sent[1])
no = ask(3); e.tick(); e.pressed(TOK, tg.press(2, "n")); run(); e.tick()
check("refused: nothing ran", state(no) == "denied" and len(ran) == 1 and "❌" in tg.sent[2]["text"])

# ---- нова розмова, зупинка, інший бот ----
r = ask(4); e.tick(); conf["chat"] = "gone"; e.tick()
check("the conversation was started anew: the open request still waits here", tg.sent[3]["kb"] and e.takes(r))
e.pressed(TOK, tg.press(3)); run(); conf["chat"] = "c1"; e.tick()
check("...and can be decided", state(r) == "done")
r = ask(5); e.tick(); old = tg.press(4); paused[0] = True; e.tick()
check("stopped: the buttons go out, the message sends to the window", not tg.sent[4]["kb"] and "у вікні Mozok" in tg.sent[4]["text"] and not e.takes(r))
e.pressed(TOK, old); run()
check("...a late press decides nothing", state(r) == "pending")
paused[0] = False; e.tick()
check("started again: the request comes anew", len(tg.said) == 5 and tg.sent[5]["kb"])
mute[0] = True; e.tick(); now[0] += 30; e.tick(); mute[0] = False; e.tick(); now[0] += 61; e.tick()
check("the password store was silent for a moment: the buttons stay", tg.sent[5]["kb"] and len(tg.said) == 5)
token[0] = NEWTOK; n = len(tg.calls); e.tick()
check("another bot: the old one's buttons go out through the old token", not tg.sent[5]["kb"] and tg.calls[n][0] == TOK and tg.sent[6]["kb"] and tg.calls[-1][0] == NEWTOK)
token[0] = TOK; e.tick()
conf["via"] = "session"; e.tick()
check("a session with the plugin holds the token itself: no buttons for it", not e.on and not any(m["kb"] for m in tg.sent.values()) and not e.takes(r))
conf["via"] = "chat"; e.tick()

# ---- світло на пряме прохання ----
from aihome_cc import assistant_lights as al, foresee, ha_tools as ht
rows = [{"entity_id": x, "state": "off", "attributes": {"friendly_name": n}} for x, n in (("light.a", "Вітальня: торшер"), ("light.b", "Кухня: стеля"), ("light.gate", "Ворота"), ("light.tpl", "Сцена"), ("light.yaml", "Гірлянда"), ("switch.a", "Насос"))]
reg = {"light.a": {"platform": "mqtt", "area": "Вітальня"}, "light.b": {"platform": "hue", "area": "Кухня"}, "light.gate": {"platform": "switch_as_x"}, "light.tpl": {"platform": "template"}, "switch.a": {"platform": "mqtt"}}
ht._registry, ht._states, woken = lambda: reg, lambda: rows, [[], False]
foresee._woken = lambda *_a: tuple(woken)
on = lambda *ids, srv="light.turn_on": {"service": srv, "entities": list(ids), "data": {}}
def says(text, chat="c1", **k): talk._jobs[chat] = types.SimpleNamespace(chat=chat_obj, asked=text, **k)
chat_obj = chat
say = lambda clean=on("light.a"), chat="c1", tool="ha_call", summary="light.turn_on": e.asked(tool, clean, summary, chat)
check("nobody asked: a request", not say())
says(None); check("the turn holds somebody else's words: a request", not say())
says("увімкни світло"); check("the owner's own words: lights switch at once", say() and say(on("light.a", "light.b", srv="light.toggle")))
check("only lights, only named, only on and off", not any(map(say, (on("switch.a", srv="switch.turn_on"), on("light.a", "switch.a"), on(), on("light.a", srv="light.other")))))
check("what may stand behind a light is asked about: a wrapped relay, a template, not in the registry", not any(say(on(x)) for x in ("light.gate", "light.tpl", "light.yaml")))
check("another tool, another conversation or a warning: a request", not say(tool="action_run") and not say(chat="c9") and not say(chat="") and not say(summary="⚠ x"))
woken[0] = ["Ворота за світлом"]; check("it would wake an automation: a request", not say())
woken[:] = [[], True]; check("not every automation could be checked: a request", not say()); woken[1] = False
ht._registry = lambda: 1 / 0; check("the home did not answer: a request", not say()); ht._registry = lambda: reg
for text, yes in (("дякую", False), ("що сталося сьогодні?", False), ("у вітальні", True), ("зроби темніше", True), ("turn on the lamp", True), ("на кухні", False),
                  ("що там в освіті?", False), ("привітай Світлану", False), ("book a flight", False), ("чому світло не горить?", False), ("не вмикай світло", False), ("don't touch the light", False), ("хто ввімкнув лампу", False), ("lights on", True), ("увімкни освітлення", True),
                  ("яке світло зараз увімкнене", False), ("which lights are on", False), ("світло горить?", False), ("перестань вмикати світло", False)):
    says(text); check(f"«{text}»: {'at once' if yes else 'a request'}", say() is yes)
says("увімкни світло")
rows += [{"entity_id": "light.all", "state": "off", "attributes": {"entity_id": ["light.a", "light.in"]}}, {"entity_id": "light.in", "state": "off", "attributes": {"entity_id": ["light.b"]}}]
reg |= {"light.all": {"platform": "group"}, "light.in": {"platform": "group"}}
check("a group of plain lamps switches at once", say(on("light.all")))
for x in ("light.gate", "light.yaml", "switch.a", "light.ghost"): rows[-1]["attributes"]["entity_id"] = [x]; check(f"...but not when {x} hides deep inside", not say(on("light.all")))
real_woken = foresee._woken; foresee._woken = lambda ht_, r_, m_, blind: (blind.append(1), ([], False))[1]
check("Home Assistant did not answer what it would wake: a request", not say()); foresee._woken = real_woken
chat.events.append({"kind": "user", "by": "window"}); check("the turn goes on with words from the window: a request", not say()); chat.events.pop()
conf["lights"] = False; check("the person can take it back", not say()); del conf["lights"]
sealed[0] = "new"; check("settings nobody confirmed give nothing", not say() and not e._live()); sealed[0] = "bad"; check("...nor changed by another hand", not say() and not e._live()); sealed[0] = "ok"
talk._jobs.clear()
got = []; real_ask = talk._ask; talk._ask = lambda h, text, mid=None, direct=False: got.append((direct, mid)[0] if mid == 5 else "no id")
msg = {"text": "увімкни", "message_id": 5, "from": {"id": int(OWNER)}, "chat": {"id": int(OWNER), "type": "private"}}
for more in ({}, {"forward_origin": {"type": "user"}}, {"forward_date": 1}, {"reply_to_message": {"text": "увімкни все"}}, {"quote": {"text": "x"}}, {"external_reply": {}}, {"via_bot": {"id": 1}}): talk._one(0, dict(msg, **more))
talk._ask = real_ask
check("forwarded, quoted and other bots' words are not the owner's request", got[0] is True and not any(got[1:4]) and not got[4] and not got[6], got)

# чиї слова в ході: справжні _ask і _relay
class Chat:
    def __init__(self): self.meta, self.lock, self.pending, self.owed, self.seq, self.busy, self.heard = {"id": "c1", "role": "assistant", "title": "П"}, threading.RLock(), {}, [], 0, False, []; self.events = []
    def send(self, text, by, context=""): self.heard.append((text, context)); self.busy = True; self.events.append({"kind": "user", "by": by})
    def wait(self, *_a): time.sleep(0.01); return {"rev": 1, "events": [], "pending": []}
    def interrupt(self, *_a): self.busy = False
c = fac.chats.chats["c1"] = Chat(); talk._chat = lambda: c; talk._now = lambda: now[0]
eyes = lambda: [p["message_id"] for _t, m, p in tg.calls if m == "setMessageReaction" and "👀" in p["reaction"]]
def until(fn):
    t = time.monotonic() + 5
    while not fn() and time.monotonic() < t: time.sleep(0.01)
    return fn()
talk._ask(talk._halts, "привіт", 51); check("a message taken to work gets the eyes", until(lambda: eyes() == [51])); talk.halt(); c.busy = False
c.owed = [1] * T.QUEUE; talk._ask(talk._halts, "ще", 52); time.sleep(0.1); check("...one turned away does not", eyes() == [51] and tg.said[-1] == T.BUSY); c.owed = []
stuck = threading.Event(); send = talk._send; talk._send = lambda m, *a, **k: stuck.wait(5) if m == "setMessageReaction" else send(m, *a, **k)
t0 = time.monotonic(); talk._ask(talk._halts, "ще раз", 53); check("slow Telegram does not hold the request itself", c.heard[-1][0] == "ще раз" and time.monotonic() - t0 < 2); stuck.set(); talk._send = send; talk.halt(); c.busy = False; now[0] += 400
talk._ask(talk._halts, "увімкни світло", direct=True)
check("a direct request is known for its turn only", talk.asked_for("c1") == "увімкни світло" and talk.asked_for("c9") == "")
talk._ask(talk._halts, "чуже"); check("somebody else's words in the same turn take the trust away", talk.asked_for("c1") == "")
talk._ask(talk._halts, "увімкни світло", direct=True); check("...and a new request does not bring it back", talk.asked_for("c1") == "")
talk.halt(); check("the stop switch forgets it", not talk._jobs)
now[0] += 400; c.busy = False; talk._ask(talk._halts, "увімкни світло", direct=True); talk.halt(); c.busy = False; c.events.append({"kind": "text", "text": "Де саме?"}); talk._ask(talk._halts, "усюди", direct=True)
check("an answer is read together with the request before it", "світло" in talk.asked_for("c1")); talk.halt(); now[0] += 400; c.busy = False
talk._ask(talk._halts, "усюди", direct=True); check("...but not with an old one", talk.asked_for("c1") == "усюди"); talk.halt(); c.busy = False
talk._ask(talk._halts, "розкажи мені докладно про погоду на завтра вранці", direct=True); check("a longer message has its own meaning", "усюди" not in talk.asked_for("c1"))
talk.halt(); c.busy = False; talk._ask(talk._halts, "увімкни світло", direct=True); talk.halt(); c.busy = False; c.events.append({"kind": "text", "text": "Увімкнено."}); talk._ask(talk._halts, "покажи журнал", direct=True)
check("the agent asked nothing: the next message stands alone", talk.asked_for("c1") == "покажи журнал")
c.events.append({"kind": "user", "by": "window"}); check("the owner went on in the window: the words from here are spent", talk.asked_for("c1") == "")
talk._ask(talk._halts, "добре, світло", direct=True); check("...and the next message from here does not bring them back", talk.asked_for("c1") == ""); talk.halt(); now[0] += 400
c.busy = True; talk._ask(talk._halts, "увімкни світло", direct=True); check("a turn begun in the window is not a request from here", talk.asked_for("c1") == ""); talk.halt()
fac.chats.chats["c1"] = chat; talk._gen = 1

# шлюз: увесь шлях виклику
class Gate(g.AgentGateway):
    def __init__(self): self.facade, self.log, self.approvals, self.rules, self.done = fac, log, ap, types.SimpleNamespace(has=lambda *_a: False), []
    def _plan(self, tool, args): return dict(on(args["entities"])), "confirm", "Виконати в Home Assistant", "Лампа", "light.turn_on"
    def _perform(self, tool, clean, actor, title, target, rid=""): self.done.append(actor); return "ok"
    def _rule(self, *_a): return None
def call(role, chat="c1", ent="light.a"):
    mark = g.ORIGIN.set({"chat": chat})
    try: return gate.call("ha_call", {"service": "light.turn_on", "entities": ent}, "mcp:Codex", role=role)
    finally: g.ORIGIN.reset(mark)
gate = Gate(); says("увімкни світло"); n = len(ap.pending())
check("the gateway: done at once, no request, the journal says why", call("assistant")["status"] == "ok" and gate.done == [f"mcp:Codex ({g.ASKED})"] and len(ap.pending()) == n)
check("...another role or a wrapped relay waits for the owner", call("")["status"] == "approval_required" and call("assistant", ent="light.gate")["status"] == "approval_required" and len(gate.done) == 1)
talk._jobs.clear()
for x in ap.pending():
    if x["id"] != r["id"]: ap.decide(x["id"], False, "вікно")
e.tick()

# ---- той самий запит іншої розмови; ніхто не слухає ----
twin = ask(20, "c9"); check("another conversation's request is not ours", not e.takes(twin))
n = len(tg.said); same = ask(20); e.tick()
check("the same request asked for here too: it is shown here", same["id"] == twin["id"] and e.takes(same) and len(tg.said) == n + 1)
ap.decide(twin["id"], False, "вікно"); e.tick()
lost = []; fac.gateway.notify_lost = lambda rec: lost.append(rec["id"])
talk.error = "зайнято"; deaf = ask(21); n = len(tg.said); e.tick()
check("another program holds the bot: no dead buttons, the other ways are free", len(tg.said) == n and not e.takes(deaf) and not lost and deaf["id"] in sep._pending_ids())
now[0] += 61; e.tick(); e.tick(); check("...and after a minute an ordinary notification, once", lost == [deaf["id"]], lost)
shown = ask(22); talk.error = ""; e.tick(); m = len(tg.said); talk.error = "зайнято"; e.tick(); check("deaf for a moment: open buttons wait", tg.sent[m]["kb"]); now[0] += 61; e.tick(); e.tick()
check("...for a minute, then go out, and each request is told of once", not any(x["kb"] for x in tg.sent.values()) and lost == [deaf["id"], shown["id"]], lost)
ap.decide(shown["id"], False, "вікно"); now[0] += 1
mute[0], talk.error = True, ""; late = ask(23); e.tick(); now[0] += 61; e.tick(); check("a silent password store: the request is told of in another way", lost[-1] == late["id"] and not e.takes(late), lost); mute[0] = False
ap.decide(late["id"], False, "вікно"); e.tick()
talk.error = ""; n = len(tg.said) - 1; e.tick(); check("the bot is ours again: the request comes", len(tg.said) == n + 1 and e.takes(deaf))
ap.decide(deaf["id"], False, "вікно"); e.tick()

# ---- збої ----
r = ask(5); e.tick(); last = len(tg.said); e2 = make(); e2.tick()
check("after a restart the old buttons go out and the request comes anew", not tg.sent[last]["kb"] and tg.sent[last + 1]["kb"])
ap.decide(r["id"], False, "вікно"); e2.tick()
check("decided in the window: the message says so", "у вікні Mozok" in tg.sent[last + 1]["text"] and not tg.sent[last + 1]["kb"])
helper.asks = e2; bad = ask(6); real = e2._put
def refuse(*a): raise TelegramError("Bad Request: can't parse", 400)
e2._put = refuse; e2.tick(); e2._put = real
check("Telegram refused this very message: the person is told where to decide", tg.said[-1] == aa.WINDOW and not e2.takes(bad), tg.said[-1])
ok2 = ask(7); e2.tick(); check("the next request still comes here only", e2.takes(ok2) and ok2["id"] not in sep._pending_ids())
lang = ["en"]; cfg.get = lambda k, dflt=None: conf if k == "assistant" else lang[0] if k == "ui.lang" else dflt
e2.tick(); paused[0] = True; e2.tick(); check("stopped: said in the person's language", i18n.tr(aa.OFF, "en") in tg.sent[len(tg.said)]["text"], tg.sent[len(tg.said)]["text"]); paused[0] = False
check("every new text has a translation", all(i18n.tr(x, "en") != x for x in (aa.OFF, aa.WINDOW, A.CHANGED, "Спершу ввімкніть кнопки дозволів у чаті.")))

# ---- хто власник, знає печатка ----
class Kr:
    d = {}
    def get_password(self, s, a): return self.d.get((s, a))
    def set_password(self, s, a, v): self.d[(s, a)] = v
kr = Kr(); seal = Seal(log, keyring_fn=lambda: kr, home=d)
class Conf:
    def __init__(self, v): self.v = {"assistant": v}
    def get(self, k, dflt=None): return self.v.get(k, dflt)
    def set(self, k, v):
        if k == "assistant": self.v[k] = v
        else: self.v["assistant"][k.split(".")[1]] = v
def helper_of(conf): return A.Assistant(types.SimpleNamespace(config=Conf(conf), agents=fac.agents, chats=types.SimpleNamespace(place=None)), log, lambda: kr, seal=seal)
old = {"enabled": True, "name": "П", "owner": OWNER, "via": "chat"}
kr.set_password(A._SERVICE, A._ACCOUNT, TOK)
h = helper_of(dict(old)); check("connected before the buttons existed: not confirmed yet", h.sealed() == "new")
try: h.set_lights(False); said = ""
except A.AssistantError as x: said = str(x)
check("...and the switch does not confirm it on the way", "кнопки дозволів" in said and h.sealed() == "new")
h._keep(dict(old)); check("a new code from the owner confirms", h.sealed() == "ok"); h.set_lights(False); check("the switch keeps the seal", h.sealed() == "ok" and not h.lights())
for bad in ({"owner": "666"}, {"lights": True}, {"via": "session"}):
    x = helper_of(dict(h.conf(), **bad)); blessed = dict(kr.d); check(f"{next(iter(bad))} changed in the file: nothing works", x.sealed() == "bad")
    try: x.ensure(); said = ""
    except A.AssistantError as y: said = str(y)
    again = []
    for click in (lambda: x.set_lights(True), x.to_chat):
        try: click(); again.append("")
        except A.AssistantError as y: again.append(str(y))
    check("...the bot is not listened to, and no click blesses it", said == A.CHANGED and again == [A.CHANGED] * 2 and not x.talk.on and x.sealed(fresh=True) == "bad" and kr.d == blessed)
x = helper_of(dict(h.conf(), lights=True)); x.via = lambda fresh=False: "chat"; x.save("Помічник", TOK, OWNER)
check("a new code after such a change: the owner is known again, lights are asked about", x.sealed(fresh=True) == "ok" and not x.lights())
real_via = A._claude_exe, A.Assistant._pick; A._claude_exe, A.Assistant._pick = lambda: "claude", lambda self: "claude"
x = helper_of(dict(old, chat="c1")); x.save("Помічник", TOK, OWNER)
check("confirmed by a new code: the same conversation goes on, though a new assistant would be a session", x.conf()["via"] == "chat" and x.conf()["chat"] == "c1" and x.sealed(fresh=True) == "ok", x.conf())
x = helper_of(dict(old, chat="c1", owner="666555")); x.save("Помічник", TOK, OWNER)
check("...also when somebody had changed the owner in the file, but then the conversation is new", x.conf()["via"] == "chat" and "chat" not in x.conf() and x.conf()["owner"] == OWNER, x.conf())
A._claude_exe, A.Assistant._pick = real_via
x = helper_of(dict(old, chat="c1")); x.via = lambda fresh=False: "chat"; x.save("Помічник", TOK, "88001122"); check("another owner starts a conversation of their own", "chat" not in x.conf())
x = helper_of(dict(old)); x._keep(dict(old)); keep = x.facade.config.set
def full(*_a): raise OSError("диск")
x.facade.config.set = full
try: x.set_lights(False); said = ""
except OSError as y: said = str(y)
check("the settings could not be written: the old ones stay and are still trusted", said == "диск" and x.lights() and x.sealed(fresh=True) == "ok"); x.facade.config.set = keep
class Dumb(Kr):
    def get_password(self, s, a): raise OSError("зачинено")
    set_password = lambda *_a: 1 / 0
x = A.Assistant(x.facade, log, lambda: Dumb(), seal=Seal(log, keyring_fn=lambda: Dumb(), home=d)); again = []
for click in (lambda: x.set_lights(False), x.to_chat):
    try: click(); again.append("")
    except A.AssistantError as y: again.append(str(y))
check("the password store is shut: said so, nothing changed", again == [A.NO_VAULT] * 2 and x.lights(), again)
check("that is translated too", i18n.tr(A.NO_VAULT, "en") != A.NO_VAULT)
from aihome_cc import agent_guard
check("the list of open messages is closed to agents", "assistant_asks_open" in agent_guard.STATE_FILES)
print(f"{ok} ok, {fail} fail"); raise SystemExit(bool(fail))

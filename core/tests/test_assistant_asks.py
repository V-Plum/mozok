"""AH-351: запити помічника з кнопками в тому ж чаті Telegram: чиї запити, хто вирішує, що буває, коли помічника зупинили."""
import json, logging, pathlib, tempfile, time, types
import _env  # noqa: F401
from aihome_cc import agent_gateway as g, agent_roles, assistant_asks as aa, assistant_chat as T, i18n, tg_approve as ta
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
chat = types.SimpleNamespace(meta={"id": "c1", "role": "assistant", "title": "Помічник"}, pending={}, lock=__import__("threading").RLock())
fac = types.SimpleNamespace(gateway=Gw(), config=cfg, journal=types.SimpleNamespace(add=lambda *a: None), agents=types.SimpleNamespace(jarvis_paused=lambda: paused[0]),
                            chats=types.SimpleNamespace(chats={"c1": chat}))
talk = T.TgTalk(fac, log, api=tg, state=d / "s.json", folder=d)
helper = types.SimpleNamespace(lights=lambda: conf.get("lights") is not False, conf=lambda: conf, via=lambda: conf["via"], token=lambda: None if mute[0] else token[0], talk=talk)
fac.assistant = helper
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
talk._token, talk._owner, talk._gen = TOK, OWNER, 1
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
mute[0] = True; e.tick(); mute[0] = False; now[0] += 61; e.tick()
check("the password store was silent for a moment: the buttons stay", tg.sent[5]["kb"] and len(tg.said) == 5)
token[0] = NEWTOK; n = len(tg.calls); e.tick()
check("another bot: the old one's buttons go out through the old token", not tg.sent[5]["kb"] and tg.calls[n][0] == TOK and tg.sent[6]["kb"] and tg.calls[-1][0] == NEWTOK)
token[0] = TOK; e.tick()
conf["via"] = "session"; e.tick()
check("a session with the plugin holds the token itself: no buttons for it", not e.on and not any(m["kb"] for m in tg.sent.values()) and not e.takes(r))
conf["via"] = "chat"; e.tick()

# ---- світло на пряме прохання ----
on = {"service": "light.turn_on", "entities": ["light.a", "light.b"], "data": {}}
say = lambda clean=on, chat="c1", tool="ha_call", summary="light.turn_on": e.asked(tool, clean, summary, chat)
check("nobody asked: a request", not say())
talk.direct = True
check("the owner's own words: lights switch at once", say())
check("only lights, only named, only on and off", not any(say(dict(on, **x)) for x in ({"service": "switch.turn_on", "entities": ["switch.a"]}, {"service": "homeassistant.turn_on", "entities": ["light.a", "lock.b"]}, {"entities": []}, {"service": "light.other"})))
check("another tool, another conversation or a warning: a request", not say(tool="action_run") and not say(chat="c9") and not say(chat="") and not say(summary="⚠ x"))
conf["lights"] = False; check("the person can take it back", not say()); del conf["lights"]
got = []; real_ask = talk._ask; talk._ask = lambda h, text, direct=False: got.append(direct)
msg = {"text": "увімкни", "from": {"id": int(OWNER)}, "chat": {"id": int(OWNER), "type": "private"}}
for more in ({}, {"forward_origin": {"type": "user"}}, {"forward_date": 1}, {"reply_to_message": {"text": "увімкни все"}}, {"quote": {"text": "x"}}, {"external_reply": {}}, {"via_bot": {"id": 1}}): talk._one(0, dict(msg, **more))
talk._ask = real_ask
check("forwarded, quoted and other bots' words are not the owner's request", got[0] is True and not any(got[1:4]) and not got[4] and not got[6], got)
talk.direct = False
class Ask:
    asked = staticmethod(lambda *a: True)
gate = types.SimpleNamespace(facade=types.SimpleNamespace(assistant=types.SimpleNamespace(asks=Ask())))
check("the gateway: only the assistant's role", g.AgentGateway._asked(gate, "ha_call", on, "", "assistant") and not any(g.AgentGateway._asked(gate, "ha_call", on, "", r) for r in ("", "voice", "maker")))

# ---- збої ----
last = len(tg.said); e2 = make(); e2.tick()
check("after a restart the old buttons go out and the request comes anew", not tg.sent[last]["kb"] and tg.sent[last + 1]["kb"])
ap.decide(r["id"], False, "вікно"); e2.tick()
check("decided in the window: the message says so", "у вікні Mozok" in tg.sent[last + 1]["text"] and not tg.sent[last + 1]["kb"])
helper.asks = e2; bad = ask(6); real = e2._put
def refuse(*a): raise TelegramError("Bad Request: can't parse", 400)
e2._put = refuse; e2.tick(); e2._put = real
check("Telegram refused this very message: the person is told where to decide", tg.said[-1] == aa.WINDOW and not e2.takes(bad), tg.said[-1])
check("every new text has a translation", all(i18n.tr(x, "en") != x for x in (aa.OFF, aa.WINDOW)))
print(f"{ok} ok, {fail} fail"); raise SystemExit(bool(fail))

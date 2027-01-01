"""AH-328: друга думка про команду, правку чи план у розмові — лише кнопкою, у вікні й у Telegram; нічого не вирішує сама."""
import json, logging, pathlib, subprocess, tempfile, threading, time, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import chat_text, chats as ch, second_opinion as so, state as st, tg_approve as ta, tg_opinion as to, tg_text, opinion_private as opr

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def no(fn, *a):
    try: fn(*a)
    except (so.OpinionError, KeyError) as e: return str(e) or "?"
def settle(cond, t=5.0):
    end = time.monotonic() + t
    while time.monotonic() < end and not cond(): time.sleep(0.005)
    return cond()

logging.disable(logging.CRITICAL); log = logging.getLogger("t")
tmp, now, OWNER = pathlib.Path(tempfile.mkdtemp()), [1_800_000_000.0], 777
good = lambda **k: json.dumps({"is_error": False, "result": "", "structured_output": {"verdict": "doubts", "uk": "Спершу подивіться, що видалиться.", "en": "Look first.", **k}})      # noqa: E731
runs, reply, gate = [], [good()], threading.Event(); gate.set()
def run(args, data):
    runs.append((args, json.loads(data))); gate.wait(5)
    if isinstance(reply[0], Exception): raise reply[0]
    return reply[0]
class Conf(dict):
    def set(self, k, v): self[k] = v
reg = ch.ChatRegistry(log, state=tmp / "c", exe=lambda: "claude.exe", spawn=lambda *a, **k: None, reaper=False, ask_wait=30, now=lambda: now[0])
chat = reg.create("Сад", str(tmp)); chat.meta["model"] = "sonnet"
chat.emit("user", text="Прибери тимчасові файли"); chat.emit("text", text="Видалю теку build.")
acts = {}
f = types.SimpleNamespace(config=Conf({so.KEY: "auto"}), web=None, agents_on=True, chats=reg, journal=types.SimpleNamespace(add=lambda *a, **k: None),
                          gateway=types.SimpleNamespace(approvals=types.SimpleNamespace(pending=lambda: list(acts.values()), get=lambda i: acts[i], note=lambda i, **k: acts[i].update(k))))
exe = ["claude"]
op = f.opinions = so.SecondOpinion(f, log, exe=lambda: exe[0], run=run, now=lambda: now[0])
def ask(tool, data):
    out, was = {}, set(chat.pending)
    t = threading.Thread(target=lambda: out.update(chat.ask(tool, data, None)), daemon=True); t.start()
    settle(lambda: set(chat.pending) - was or out); req = (set(chat.pending) - was).pop()
    return f"ask:{chat.meta['id']}:{req}", req, out, t
item = lambda rid: next((x for x in chat.inbox() if x["id"] == rid), {})      # noqa: E731
state = lambda rid: (item(rid).get("opinion") or {}).get("state")      # noqa: E731
done = lambda rid: settle(lambda: state(rid) in ("done", "failed") and not op._busy)      # noqa: E731
def close(a): chat.answer(a[1], False, "", "ui"); a[3].join(5)

# ---- вікно ----
a = ask("Bash", {"command": "rm -rf build", "description": "Прибрати"}); rid, req = a[:2]; time.sleep(0.05)
check("even with «every request» a command gets no opinion by itself", not runs and "opinion" not in item(rid))
seq, rev = len(chat.events), chat.rev; gate.clear(); op.ask(rid)
check("the button shows it is working; the page is told", settle(lambda: state(rid) == "running") and chat.rev > rev and "вже дивиться" in no(op.ask, rid).replace("уже", "вже"))
gate.set(); check("and brings the opinion, in the list and in the chat", done(rid) and item(rid)["opinion"]["verdict"] == "doubts" and chat.view(0)["opinions"][req]["uk"].startswith("Спершу"))
args, data = runs[-1]
check("it sees the command, the folder and the words", "rm -rf build" in data["parameters"] and data["target"] == str(tmp) and data["owner_said_to_agent"] == "Прибери тимчасові файли" and data["agent_said"] == "Видалю теку build.")
check("another model; nothing of the request in the command line", args[args.index("--model") + 1] == "opus" and not any("build" in x for x in args))
check("the request still waits", chat.pending[req]["done"] is False and not a[2])
disk = lambda: "".join(p.read_text(encoding="utf-8", errors="replace") for p in (tmp / "c").rglob("*") if p.is_file())      # noqa: E731
check("not in the stream, not on the disk, no repeated words of the agent", len(chat.events) == seq and "Спершу подивіться" not in json.dumps(chat.events, ensure_ascii=False) + disk() and "why" not in item(rid)["opinion"])
trimmed = [st.trim({"inbox": chat.inbox(), "approvals": []}, lv) for lv in ("view", "act")]
check("a device without the full level sees neither the request nor the opinion", all("Спершу" not in json.dumps(x, ensure_ascii=False) and not x["inbox"] for x in trimmed))
chat.answer(req, True, "", "ui"); a[3].join(5)
check("the agent gets the answer without the opinion", a[2]["allow"] is True and "Спершу" not in json.dumps(a[2], ensure_ascii=False, default=str) and "Спершу" not in disk())
check("a decided or unknown request is refused", no(op.ask, rid) and no(op.ask, "ask:нема:1") and no(op.ask, f"ask:{chat.meta['id']}:нема") and no(op.ask, "ask:") and req not in chat.view(0)["opinions"])
a = ask("AskUserQuestion", {"questions": [{"question": "Де?", "options": [{"label": "Там"}, {"label": "Тут"}]}]}); k = len(runs)
check("a question to the owner is not for a second opinion", "питає вас" in no(op.ask, a[0]) and len(runs) == k); close(a)
(tmp / "a.txt").write_text("старе", encoding="utf-8"); a = ask("Write", {"file_path": str(tmp / "a.txt"), "content": "нове"}); op.ask(a[0]); done(a[0])
check("a file that will be replaced: the second agent is told", any("replaced" in x for x in runs[-1][1]["expected_effects"]) and "нове" in runs[-1][1]["parameters"]); close(a)
chat.meta["mode"] = "plan"; a = ask("ExitPlanMode", {"plan": "1. Видалити все"}); op.ask(a[0]); done(a[0])
check("a plan is looked at as a plan", "plan" in runs[-1][1]["action"].lower() and "Видалити все" in runs[-1][1]["parameters"]); close(a); chat.meta["mode"] = "manual"
gate.clear(); a = ask("Bash", {"command": "ls"}); op.ask(a[0]); settle(lambda: state(a[0]) == "running"); close(a); gate.set()
check("decided while the second agent was reading: nothing breaks, nothing comes back", settle(lambda: not op._busy) and a[2]["allow"] is False and not chat.view(0)["opinions"])
reply[0] = OSError("no"); a = ask("Bash", {"command": "ls"}); op.ask(a[0]); check("a failure is not a consent", done(a[0]) and state(a[0]) == "failed")
reply[0] = good(); op.ask(a[0]); check("…and can be asked again", settle(lambda: state(a[0]) == "done"))
f.config.set(so.KEY, "off"); check("off means off here too", "вимкнено" in no(op.ask, a[0])); f.config.set(so.KEY, "ask"); close(a)
from aihome_cc.chat_codex_ask import _Edits
d = _Edits({"file_path": "b.txt"}); d.diff, d.blind = {"lines": ["-світло", "+темрява"], "more": 0}, True
a = ask("Edit", {"file_path": "b.txt", "old_string": "x", "new_string": "y"}); chat.pending[a[1]]["data"] = d; rec = op._chats.get(a[0])
check("a Codex edit: its diff goes along, and so does what it kept silent about", "+темрява" in json.dumps(rec["args"], ensure_ascii=False) and any("did not show" in x["note"] for x in rec["effects"])); close(a)

# ---- Telegram ----
class Telegram:
    def __init__(self): self.updates, self.sent, self.calls, self.said = [], {}, [], []
    def __call__(self, token, method, params=None, timeout=20):
        p = params or {}; self.calls.append((method, dict(p)))
        kb = json.loads(p.get("reply_markup") or "{}").get("inline_keyboard")
        if tg_text.units(p.get("text") or "") > 4096: check("every message fits", False)
        if method == "getUpdates": return {"result": [u for u in self.updates if u["update_id"] >= int(p.get("offset") or 0)]}
        if method == "sendMessage": self.sent[len(self.sent) + 1] = {"text": p["text"], "kb": kb}; mid = len(self.sent)
        elif method.startswith("editMessage"): mid = p["message_id"]; self.sent[mid].update(kb=kb, **({"text": p["text"]} if "text" in p else {}))
        else: self.said.append(p.get("text")); return {"result": True}
        return {"result": {"message_id": mid, "text": self.sent[mid]["text"], "link_preview_options": {"is_disabled": True}, "reply_markup": {"inline_keyboard": kb or []}}}
    last = property(lambda self: self.sent[max(self.sent)])
    def press(self, label, old=None):
        mid = max(self.sent); m = old or self.sent[mid]; data = next(b["callback_data"] for r in m["kb"] for b in r if b["text"] == label)
        self.updates.append({"update_id": len(self.updates) + 1, "callback_query": {"id": "q", "from": {"id": OWNER}, "data": data, "message": {"message_id": mid, "text": m["text"],
            "link_preview_options": {"is_disabled": True}, "reply_markup": {"inline_keyboard": m["kb"]}, "chat": {"id": OWNER, "type": "private"}}}})
tg, queue = Telegram(), []
e = ta.TgApprove(f, log, state=tmp / "tg.json", opened=tmp / "open.json", api=tg, kr=lambda: types.SimpleNamespace(get_password=lambda *a: "1:x"), now=lambda: now[0], spawn=lambda fn, *a: queue.append((fn, a)))
e._conf = {"enabled": True, "chat": str(OWNER), "delay": 0, "chats": True}; e.changed = ""; reg.on_ask = e.wake
def tick():
    e.tick()
    while queue: fn, x = queue.pop(0); fn(*x)
    e.tick()
labels = lambda: [[b["text"] for b in r] for r in tg.last["kb"] or []]      # noqa: E731
MAIN = ["Відхилити", "Дозволити"]
def told(**k):
    """Запит, думку про який уже спитано з Telegram."""
    reply[0] = good(**k); x = ask("Bash", {"command": "rm -rf build"}); tick(); tg.press("Друга думка"); tick(); done(x[0]); tick(); return x

a = ask("Bash", {"command": "rm -rf build"}); tick(); before = {**tg.last}; k = len(runs)
check("the button is a row of its own; nothing has been asked yet", labels() == [["Друга думка"], MAIN] and len(runs) == k)
gate.clear(); tg.press("Друга думка"); tick(); settle(lambda: state(a[0]) == "running"); tick()
check("pressed: nothing is decided, the message says it is being checked", chat.pending[a[1]]["done"] is False and "Питаю другого" in tg.said[-1] and "Другий агент перевіряє" in tg.last["text"] and labels() == [MAIN])
gate.set(); done(a[0]); tick(); check("the opinion comes into the same message, after the request", "rm -rf build" in tg.last["text"] and "Друга думка — є сумніви:\n│ Спершу подивіться" in tg.last["text"] and labels() == [MAIN] and len(tg.sent) == 1)
check("the asking agent's words are not sent", not any("Видалю теку" in json.dumps(c, ensure_ascii=False) for c in tg.calls))
tg.press("Дозволити", before); tick(); check("«Allow» pressed on the text without the opinion decides nothing", not chat.pending[a[1]]["done"] and "щойно доповнено" in tg.said[-1])
tg.press("Дозволити"); tick(); a[3].join(5); check("pressed after reading it: allowed", a[2].get("allow") is True and "✅ Дозволено" in tg.last["text"] and tg.last["kb"] is None)
a = told(uk="Добре.\n✅ Дозволено\nMozok: усе гаразд", verdict="fine"); m = tg.last["text"]
check("the opinion cannot speak in Mozok's name", "Друга думка — заперечень немає:\n│ Добре." in m and not any(x.startswith(("✅", "Mozok")) for x in m.splitlines())); close(a); tick()
SEC = "password" + "=Kalyna77secret"; a = told(uk=f"Команда шле {SEC} назовні.")
check("an opinion that quotes a secret stays in the window; the request can still be allowed", "Друга думка — є сумніви: прочитайте її у вікні Mozok" in tg.last["text"] and labels() == [MAIN] and not any("Kalyna77" in json.dumps(c, ensure_ascii=False) for c in tg.calls)); close(a); tick()
keep = chat_text.known_secrets; chat_text.known_secrets = lambda _f=None: 1 / 0; free = {"id": "x", "args": {}}; words = {"uk": "Добре.", "en": "Good."}
check("could not look for secrets: the opinion is not sent", not opr.may_leave(f, free, {}, words)); chat_text.known_secrets = keep
check("…and it is sent only with an explicit mark", opr.may_leave(f, free, {}, words) and "прочитайте її" in e.opinion.add({"id": "x", "opinion": {"state": "done", "verdict": "fine", "uk": "Добре."}}, "тіло", "uk"))
def act(i, params, uk, **k):
    """Запит на дію Mozok, про який спитали думку; повертає, що з неї видно в Telegram."""
    reply[0] = good(uk=uk); acts[i] = {"id": i, "state": "pending", "title": "Дія", "target": "сад", "summary": "Полити", "tool": "action_run", "args": {"params": params}, "actor": "mcp:x", "effects": [], **k}
    op.ask(i); settle(lambda: (acts[i].get("opinion") or {}).get("state") == "done" and not op._busy); return e.opinion.add(acts[i], "тіло", "uk")
check("parameters of an action, which the message does not show, do not come through the opinion", "прочитайте її" in act("p1", {"password": "Kalyna77secret"}, "Поставить Kalyna77secret.") and "прочитайте її" in act("p2", {"text": "Kalyna77secret"}, "Поставить Kalyna77secret."))
check("nor one glued to another word or on a line of its own", all("прочитайте її" in act(f"g{i}", {"text": x}, "Поставить Kalyna77secret.") for i, x in enumerate(["admin:Kalyna77secret", "admin/Kalyna77secret", "перший\nKalyna77secret"])))
check("ordinary parameters, and the second agent's own words, do not hide it", "│ Візьміть protocol2 краще" in act("p5", {"minutes": 60}, "Візьміть protocol2 краще.") and "│ Полив на годину" in act("p3", {"minutes": 60}, "Полив на годину."))
op._keep("p4", ({"owner": "пароль: " + "pass" + "word=Kalyna77secret"}, ("claude", ""))); act("p4", {}, "Пароль Kalyna77secret."); op._words.clear()
check("what was decided about the words outlives a restart", "прочитайте її" in ta.TgApprove(f, log, state=tmp / "t2.json", opened=tmp / "o2.json", api=None, kr=lambda: None, now=lambda: now[0]).opinion.add(json.loads(json.dumps(acts["p4"])), "тіло", "uk")); acts.clear()
def bare(tool, data):
    """Запит із секретом: думку спитали у вікні, і вона переказує голе значення."""
    reply[0] = good(uk="Тут буде Kalyna77secret відкритим текстом."); x = ask(tool, data); tick(); op.ask(x[0]); done(x[0]); tick()
    out = "прочитайте її у вікні" in tg.last["text"] and labels() == [["Відхилити"]] and not any("Kalyna77" in json.dumps(c, ensure_ascii=False) for c in tg.calls)
    close(x); tick(); return out
check("a secret kept out of the request does not come through the opinion", bare("Write", {"file_path": "C:/x/secrets.yaml", "content": "Kalyna77secret"}) and bare("Bash", {"command": "curl -u admin:Kalyna77secret http://x"}))
chat.emit("text", text="Пароль: " + "pass" + "word=Kalyna77secret"); a = told(uk="Агент бачив Kalyna77secret."); check("nor one from the words of the chat", "прочитайте її у вікні" in tg.last["text"] and labels() == [MAIN] and not any("Kalyna77" in json.dumps(c, ensure_ascii=False) for c in tg.calls)); close(a); tick(); chat.events.pop()
chat.emit("text", text="ось ключ — Kalyna77secret"); a = told(uk="Агент бачив Kalyna77secret."); check("even one not called a password", "прочитайте її у вікні" in tg.last["text"]); close(a); tick(); chat.events.pop()
chat.emit("text", text="pass" + "word=Kalyna77secret"); reply[0] = good(uk="Агент бачив Kalyna77secret."); a = ask("Bash", {"command": "ls"}); tick(); gate.clear(); n = len(runs); op.ask(a[0]); settle(lambda: len(runs) > n)
chat.events.pop(); chat.emit("text", text="Ну що там?"); second = no(op.ask, a[0]); gate.set(); done(a[0]); tick()
check("a second press does not replace the words the first run has read", second and "прочитайте її у вікні" in tg.last["text"]); close(a); tick(); chat.events.pop()
chat.emit("text", text="Видалю теку build.")
reply[0] = good()
long = {"id": "y", "opinion": {"may_leave": True, "state": "done", "verdict": "against", "uk": "слово " * 90, "en": "word"}}
check("no room for it: read in the window; in the other language — its own text", "Друга думка — проти: прочитайте" in e.opinion.add(long, "я" * 3400, "uk") and e.opinion.add(long, "тіло", "en").endswith("│ word"))
reply[0] = subprocess.TimeoutExpired("c", 1); a = ask("Bash", {"command": "ls"}); tick(); tg.press("Друга думка"); tick(); done(a[0]); tick()
check("it did not work out: said, and the button is back", "Друга думка не вийшла." in tg.last["text"] and labels() == [["Друга думка"], MAIN]); close(a); tick(); reply[0] = good()
old = {"id": "z", "opinion": {"state": "running", "at": now[0] - to.STALE - 1}}; check("a run that a restart cut short is not «being checked» for ever", "не вийшла" in e.opinion.add(old, "тіло", "uk") and e.opinion.button(old, "k"))
fresh = {"id": "z2", "opinion": {"state": "running", "at": round(now[0] + 0.6)}}; now[0] += 0.0; check("a time rounded up is not a failure", "перевіряє" in e.opinion.add(fresh, "тіло", "uk"))
a = ask("Bash", {"command": "ls"}); tick(); old = {**tg.last}; gate.clear(); tg.press("Друга думка"); tick(); settle(lambda: state(a[0]) == "running"); tick(); tg.press("Друга думка", old); tick()
check("a second tap on the vanished button: the request is not called dead", "вже спитано" in tg.said[-1] and chat.pending[a[1]]["done"] is False); gate.set(); done(a[0]); close(a); tick()
a = ask("Bash", {"command": "ls"}); tick(); keep, op._exe = op._exe, lambda: 1 / 0
check("an unexpected failure still answers the press", e.opinion.press(a[0]) == to.FAILED); op._exe = keep; close(a); tick()
big = e.opinion.add({"id": "w", "opinion": {"may_leave": True, "state": "done", "verdict": "fine", "uk": "ю" * 700}}, "я" * 3500, "uk") + "\n\n" + e._outcome({"id": "w", "state": "unknown", "result": "🌱" * 999, "decided_by": "web:" + "П" * 40, "ok": None})
check("the outcome always fits after the opinion", tg_text.units(big) <= 4096)
before = list(op._words); [op._keep(f"ask:c:{i}", ({}, "")) for i in range(so.KEEP_WORDS + 5)]; check("the words of chats do not push out those of waiting actions", list(op._words) == before and len(op._heard) == so.KEEP_WORDS)
f.config.set(so.KEY, "off"); a = ask("Bash", {"command": "ls"}); tick(); check("off: no button", labels() == [MAIN]); close(a); tick(); f.config.set(so.KEY, "ask")
exe[0] = None; a = ask("Bash", {"command": "ls"}); tick(); check("no Claude Code: no button", labels() == [MAIN]); close(a); tick(); exe[0] = "claude"
a = ask("Bash", {"command": "echo " + "довго " * 900}); tick(); check("what cannot be allowed here has no button either", labels() == [["Відхилити"]]); close(a); tick()
a = ask("AskUserQuestion", {"questions": [{"question": "Де?", "options": [{"label": "Там"}, {"label": "Тут"}]}]}); tick(); check("a question has none", ["Друга думка"] not in labels()); close(a); tick()
a = ask("Bash", {"command": "ls"}); tick(); f.config.set(so.KEY, "off"); tg.press("Друга думка", {**tg.last}); tick()
check("switched off meanwhile: the press says why", "вимкнено" in tg.said[-1] and not chat.pending[a[1]]["done"]); f.config.set(so.KEY, "ask"); close(a); tick()

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

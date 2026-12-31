"""Дозволи й питання розмов у приватному чаті Telegram (AH-305): справжній реєстр розмов, несправжній Telegram."""
import json, logging, pathlib, re, sys, tempfile, threading, time, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import chat_text, chats as ch, i18n, tg_approve as ta, tg_chats as tc

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
logging.disable(logging.CRITICAL)
OWNER, now = 777, [1_800_000_000.0]
class Telegram:
    def __init__(self): self.updates, self.sent, self.calls, self.said = [], {}, [], []
    def __call__(self, token, method, params=None, timeout=20):
        p = params or {}; self.calls.append((method, dict(p)))
        kb = json.loads(p.get("reply_markup") or "{}").get("inline_keyboard")
        if method == "getUpdates":
            out = [u for u in self.updates if u["update_id"] >= int(p.get("offset") or 0)]; return {"result": out}
        if method == "sendMessage": self.sent[len(self.sent) + 1] = {"text": p["text"], "kb": kb}; mid = len(self.sent)
        elif method.startswith("editMessage"): mid = p["message_id"]; self.sent[mid].update(kb=kb, **({"text": p["text"]} if "text" in p else {}))
        else: self.said.append(p.get("text")); return {"result": True}
        return {"result": {"message_id": mid, "text": self.sent[mid]["text"], "link_preview_options": {"is_disabled": True}, "reply_markup": {"inline_keyboard": kb or []}}}
    @property
    def last(self): return self.sent[max(self.sent)]
    def press(self, label, mid=None, text=None, data=None, kb=None):
        mid = mid or max(self.sent); m = self.sent[mid]
        data = data or next(b["callback_data"] for r in (kb or m["kb"]) for b in r if b["text"].startswith(label))
        self.updates.append({"update_id": len(self.updates) + 1, "callback_query": {"id": "q", "from": {"id": OWNER}, "data": data, "message": {"message_id": mid, "text": text or m["text"],
            "link_preview_options": {"is_disabled": True}, "reply_markup": {"inline_keyboard": kb or m["kb"]}, "chat": {"id": OWNER, "type": "private"}}}})
tmp, tg, jr = pathlib.Path(tempfile.mkdtemp()), Telegram(), []
reg = ch.ChatRegistry(logging.getLogger("t"), state=tmp / "c", exe=lambda: "claude.exe", spawn=lambda *a, **k: None, reaper=False, ask_wait=20, now=lambda: now[0])
chat = reg.create("Сад", str(tmp))
fac = types.SimpleNamespace(chats=reg, gateway=types.SimpleNamespace(approvals=types.SimpleNamespace(pending=lambda: [])), journal=types.SimpleNamespace(add=lambda *a: jr.append(a)))
ring = types.SimpleNamespace(get_password=lambda *a: "1:x")
queue = []
def new(**conf):
    e = ta.TgApprove(fac, logging.getLogger("t"), state=tmp / "tg.json", opened=tmp / "open.json", api=tg, kr=lambda: ring, now=lambda: now[0], spawn=lambda fn, *a: queue.append((fn, a)))
    e._conf = {"enabled": True, "chat": str(OWNER), "delay": 0, "chats": True, **conf}; e.changed = ""; return e
e = new(); reg.on_ask = e.wake
def ask(tool, data, who=None):
    who = who or chat; out, n = {}, len(who.pending)
    t = threading.Thread(target=lambda: out.update(who.ask(tool, data, None)), daemon=True); t.start()
    end = time.monotonic() + 5
    while len(who.pending) == n and not out and time.monotonic() < end: time.sleep(0.005)
    return out, t
def tick():
    e.tick()
    while queue: fn, a = queue.pop(0); fn(*a)
    e.tick()
def answered(pair): pair[1].join(5); return pair[0]
def labels(): return [[b["text"] for b in r] for r in tg.last["kb"] or []]
def close(pair):
    for p in list(chat.pending.values()): chat.answer(p["req"], False, "", "ui")
    answered(pair); tick()

# ---- команда ----
a = ask("Bash", {"command": "cd build\nmake\tall", "description": "Зібрати", "run_in_background": True}); tick(); m = tg.last["text"]
check("the whole call is shown: the conversation, every line and every field", all(x in m for x in ("Агент просить дозволу: розмова «Сад»", "Bash", "│ │ cd build\n│ │ make⇥ all", "пояснення агента: Зібрати", "run_in_background: true", str(tmp))) and labels() == [["Відхилити", "Дозволити"]])
tg.press("Дозволити", text=m.replace("make", "ls")); tick(); check("a rewritten message allows nothing", chat.pending and "змінив" in tg.said[-1])
tg.press("Дозволити"); tick(); r = answered(a)
check("allowed once: the call runs, no standing rule appears, the message says so", r["allow"] and not chat.meta.get("allow") and not chat.meta.get("allow_until") and "✅ Дозволено" in tg.last["text"] and tg.last["kb"] is None)
check("the conversation knows where the answer came from", [x["by"] for x in chat.events if x["kind"] == "answer"] == ["telegram"])
a = ask("Bash", {"command": "ls"}); tick(); tg.press("Відхилити"); tick(); check("rejected", answered(a)["allow"] is False and "❌ Відхилено" in tg.last["text"])
a = ask("Bash", {"command": "ls"}); tick(); chat.answer(next(iter(chat.pending)), True, "", "web:Телефон"); answered(a); tick(); check("decided on another device: the message says where", "✅ Дозволено (пристрій «Телефон»)" in tg.last["text"] and tg.last["kb"] is None)
a = ask("Bash", {"command": "ls"}); tick(); p = next(iter(chat.pending.values())); chat._settle(p, False, "Хід перервано.", "mozok", forced=True); answered(a); tick(); check("the turn was stopped: dead buttons, nobody is said to have refused", "уже не діє" in tg.last["text"] and "Відхилено" not in tg.last["text"])

# ---- що не вміщається, секрети ----
a = ask("Bash", {"command": "echo " + "довго " * 900 + "\nrm -rf /"}); tick(); check("too long: no «Allow»", labels() == [["Відхилити"]] and "задовгий" in tg.last["text"])
key = tg.last["kb"][0][0]["callback_data"].partition(":")[0]; tg.press("", data=key + ":y"); tick(); check("…not even with a forged button", chat.pending and "не діє" in tg.said[-1]); close(a)
SEC = "password" + "=Kalyna77secret"; a = ask("Bash", {"command": f"curl -d {SEC} http://x"}); tick(); check("a secret in the call never reaches Telegram, and there is no «Allow»", labels() == [["Відхилити"]] and "Схоже" in tg.last["text"] and not any("Kalyna77" in json.dumps(c, ensure_ascii=False) for c in tg.calls)); close(a)
keep, chat_text.known_secrets = chat_text.known_secrets, lambda f=None: 1 / 0; a = ask("Bash", {"command": "ls"}); tick(); check("could not look for secrets: treated as if there were one", labels() == [["Відхилити"]]); chat_text.known_secrets = keep; close(a)
a = ask("Bash", {"command": "ls \u202e\u200b\r evil", "x\n✅ Mozok": 1}); tick(); check("nothing can be hidden, and nothing drawn in Mozok's name", tg.last["text"].count("�") == 3 and not re.search("^✅", tg.last["text"], re.M)); close(a)

# ---- правки ----
(tmp / "a.txt").write_text("старий вміст диска\nсвітло", encoding="utf-8")
a = ask("Edit", {"file_path": str(tmp / "a.txt"), "old_string": "світло", "new_string": ""}); tick(); m = tg.last["text"]
check("an edit: the file, what was and what will be; an empty text is seen", all(x in m for x in ("a.txt", "було: світло", "стане: (порожньо)")) and labels()[0][1] == "Дозволити" and "старий вміст" not in m); close(a)
a = ask("Write", {"file_path": str(tmp / "a.txt"), "content": "нове"}); tick(); check("a file that exists will be replaced: said; its content on the disk is not sent", "його вміст буде замінено" in tg.last["text"] and "старий вміст" not in tg.last["text"]); close(a)
from aihome_cc.chat_codex import _Edits
d = _Edits({"file_path": "b.txt"}); d.diff, d.paths = {"lines": ["-світло", "+темрява"], "more": 0}, []
rec = lambda data, tool="Edit": {"id": "ask:x", "ask": {"req": "x", "tool": tool, "data": data, "done": False}, "chat": chat}      # noqa: E731
check("a Codex edit shows its diff; an incomplete one goes with the whole patch instead", "│ │ -світло\n│ │ +темрява" in e.chats._call(rec(d)) and (d.update(patch="@@ усе"), "темрява" not in e.chats._call(rec(d)) and "@@ усе" in e.chats._call(rec(d)))[1])

# ---- план ----
chat.meta["mode"] = "plan"; a = ask("ExitPlanMode", {"plan": "1. Полити\n2. Вимкнути"}); tick(); check("a plan is shown whole", "Агент подав план" in tg.last["text"] and "│ 2. Вимкнути" in tg.last["text"] and labels() == [["Доопрацювати", "Затвердити"]])
tg.press("Затвердити"); tick(); check("approved: the conversation leaves the plan mode, the journal has it", answered(a)["allow"] and chat.meta["mode"] == "manual" and jr[-1][:3] == ("telegram", "chats.plan", True) and "План затверджено" in tg.last["text"])

# ---- питання ----
Q = lambda q, *o, **k: {"question": q, "options": [{"label": x, "description": "опис " + x} for x in o], **k}      # noqa: E731
a = ask("AskUserQuestion", {"questions": [Q("Де садити?", "Біля хвіртки", "За домом")]}); tick(); m = tg.last["text"]
check("one question: the options are buttons", all(x in m for x in ("Агент питає", "Де садити?", "1) Біля хвіртки — опис Біля хвіртки")) and labels() == [["1) Біля хвіртки"], ["2) За домом"], ["Пропустити"]])
tg.press("2)"); tick(); r = answered(a); check("one press answers", r["allow"] and r["input"]["answers"] == {"Де садити?": "За домом"} and "✅ Відповідь: За домом" in tg.last["text"])
a = ask("AskUserQuestion", {"questions": [Q("Що?", "Троянди", "М'ята", "Кущі", multiSelect=True), Q("Коли?", "Зараз", "Навесні")]}); tick(); mid = max(tg.sent)
check("two questions: nothing to send yet", labels()[-1] == ["Пропустити"] and len(labels()) == 6)
tg.press("1.1)"); tg.press("1.3)"); tick(); check("choices are seen in the text; still not everything", "Вибрано: 1 — 1, 3" in tg.last["text"] and labels()[-1] == ["Пропустити"] and chat.pending and max(tg.sent) == mid)
tg.press("1.1)"); tick(); tg.press("2.1)"); tick(); tg.press("2.2)"); tick(); check("a second press takes a choice back; one answer where one is asked", "Вибрано: 1 — 3; 2 — 2" in tg.last["text"] and labels()[-1] == ["Пропустити", "Надіслати"])
tg.press("Надіслати"); tick(); check("sent together", answered(a)["input"]["answers"] == {"Що?": "Кущі", "Коли?": "Навесні"})
a = ask("AskUserQuestion", {"questions": [Q("Де?", "Там", "Тут")]}); tick(); tg.press("Пропустити"); tick(); check("skipped", answered(a)["allow"] is False and "Питання пропущено" in tg.last["text"])
a = ask("AskUserQuestion", {"questions": [Q("Як назвати?")]}); tick(); check("no options: only the window can answer", labels() == [["Пропустити"]] and "своїми словами" in tg.last["text"])
chat.answer(next(iter(chat.pending)), True, "", "ui", answers={"0": "моє таємне слово"}); answered(a); tick(); check("words typed in the window do not go to Telegram", "у вікні Mozok" in tg.last["text"] and not any("таємне" in json.dumps(c, ensure_ascii=False) for c in tg.calls))

# ---- увімкнення, перезапуск ----
n = len(tg.sent); e.set({"chats": False}, "ui"); a = ask("Bash", {"command": "ls"}); tick(); check("switched off: conversations stay in the window", len(tg.sent) == n and not e.with_chats and not e._pending_ids())
e.set({"chats": True}, "ui"); tick(); check("switched on: the one that waits comes", len(tg.sent) == n + 1); e.set({"chats": False}, "ui"); check("switched off again: its buttons go dead", tg.last["kb"] is None and "більше не йдуть" in tg.last["text"]); e.set({"chats": True}, "ui"); tick()
e = new(); mid = max(tg.sent); e.tick(); check("a restart: the old message goes dead, no outcome is made up", tg.sent[mid]["kb"] is None and "Відхилено" not in tg.sent[mid]["text"] and max(tg.sent) == mid + 1); close(a)
check("a bot connected before this version does not start sending commands by itself", new(chats=None).with_chats is False)
now[0] += 5; e = new(delay=60); a = ask("Bash", {"command": "ls"}); n = len(tg.sent); tick(); check("the window has its minute here too", len(tg.sent) == n); close(a); e.tick()
check("nothing is kept of closed requests", not e.chats._seen and not e.chats._text and not e.chats._picks)

src = pathlib.Path(tc.__file__).read_text(encoding="utf-8")
own = [x for x in re.findall(r'"([^"\n]*[а-яіїєґ][^"\n]*)"', re.sub(r'""".*?"""|#[^\n]*', "", src, flags=re.S)) if "{" not in x and "агента " not in x and x not in ("затверджено", "повернено на доопрацювання")]
left = [x for x in own if re.search("[а-яіїєґ]", i18n.tr(x, "en"), re.I)]; check("everything has an English form", len(own) > 25 and not left or print(len(own), left))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

"""AH-348: помічник у Telegram, якого веде сам Mozok: кого слухає, як відповідає, що йому можна — з Codex і з Claude Code."""
import json, logging, pathlib, queue, tempfile, threading, time, types
import _env  # noqa: F401 — ізольована тека даних
from _codex_server import Server
from aihome_cc import agent_choice as AC, agent_gateway as gw, agent_roles as ro, assistant as A, assistant_chat as T, chats as ch, codex_cli as C, i18n, mcp_http, paths
from aihome_cc.telegram import TelegramError

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    print("  ok " if cond else "FAIL", name, "" if cond else extra)
def settle(cond, t=8.0):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.01)
    return bool(cond())

def text_of(p):
    for _ in range(100):                      # файл саме замінюють — Windows на мить не дає його читати
        try: return p.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError: return ""
        except PermissionError: time.sleep(0.02)
    raise AssertionError(f"{p.name} не читається")

log = logging.getLogger("t"); log.setLevel(logging.CRITICAL)
tmp = pathlib.Path(tempfile.mkdtemp())
TOK, OWNER = "123456:AAsecret", "55555"

class Tele:
    """Підставний Telegram: що лежить у черзі бота і що йому надіслали."""
    def __init__(self): self.box, self.calls, self.fail, self.uid, self.lock = [], [], [], 100, threading.Lock()
    def __call__(self, token, method, params=None, timeout=20):
        with self.lock: self.calls.append((token, method, dict(params or {})))
        if method == "getUpdates":
            end = time.time() + 0.05
            while time.time() < end and not self.box and not self.fail: time.sleep(0.005)
            if self.fail: raise self.fail.pop(0)
            with self.lock:
                self.box = [u for u in self.box if u["update_id"] >= params["offset"]]
                return {"ok": True, "result": list(self.box)}
        if method == "sendMessage" and self.refuse: raise self.refuse.pop(0)
        return {"ok": True}
    refuse = []
    def put(self, text="Чи все добре?", who=OWNER, chat=None, kind="private", ago=0, **kw):
        m = {"from": {"id": int(who)}, "chat": {"id": int(chat or who), "type": kind}, "date": time.time() - ago, **({"text": text} if text is not None else {}), **kw}
        with self.lock: self.uid += 1; self.box.append({"update_id": self.uid, "message": m})
    @property
    def said(self): return [p["text"] for _t, m, p in self.calls if m == "sendMessage"]
    def offsets(self): return [p["offset"] for _t, m, p in self.calls if m == "getUpdates"]

class Claude:
    """Підставний Claude Code: рядки stream-json."""
    def __init__(self, argv, cwd):
        self.argv, self.cwd, self.sent, self.code = argv, cwd, [], None
        self.out, self.err = queue.Queue(), queue.Queue(); self.stdin = self
        self.stdout, self.stderr = iter(self.out.get, None), iter(self.err.get, None)
    def write(self, s): self.sent.append(json.loads(s))
    def flush(self): pass
    def poll(self): return self.code
    def wait(self):
        while self.code is None: time.sleep(0.005)
        return self.code
    def kill(self):
        if self.code is None: self.code = -9; self.out.put(None); self.err.put(None)
    def words(self): return [m["message"]["content"] for m in self.sent if m.get("type") == "user"]
    def text(self, s): self.out.put(json.dumps({"type": "assistant", "message": {"id": "m1", "role": "assistant", "content": [{"type": "text", "text": s}]}}) + "\n")
    def done(self, s="", ok=True): self.out.put(json.dumps({"type": "result", "subtype": "success" if ok else "error_during_execution", "is_error": not ok, "result": s, "duration_ms": 5}) + "\n")

class Codex(Server):
    def words(self): return [p["input"][0]["text"] for p in self.of("turn/start") + self.of("turn/steer")]
    def text(self, s): self.item("completed", type="agentMessage", id=f"a{time.time()}", text=s)
    def end(self, s="", ok=True): Server.done(self) if ok else Server.done(self, "failed", error={"message": s})

have = {"claude": None, "codex": None}
class Conf(dict):
    def get(self, k, d=None):
        v = self
        for p in k.split("."):
            if not isinstance(v, dict) or not dict.__contains__(v, p): return d
            v = dict.get(v, p)
        return v
    def set(self, k, v):
        *a, last = k.split("."); d = self
        for p in a: d = dict.setdefault(d, p, {})
        dict.__setitem__(d, last, v)

class House:
    """Дім з одним агентом."""
    n = 0
    def __init__(self, codex, place=None, **ways):
        House.n += 1; state = tmp / f"s{House.n}"; state.mkdir()
        self.procs, self.tele, self.paused = [], Tele(), False
        def spawn(argv, cwd): self.procs.append(Codex(argv, cwd, **ways) if codex else Claude(argv, cwd)); return self.procs[-1]
        cli = C.CodexCli(log, exe=lambda: "codex.exe" if codex else None, spawn=lambda argv: Server(argv), background=False)
        self.reg = ch.ChatRegistry(log, state=state, exe=lambda: None if codex else "claude.exe", spawn=spawn, ask_wait=3, reaper=False, codex=cli)
        self.conf = Conf(assistant={"enabled": True, "owner": OWNER, "name": "Домовик"}); self.reg.choice = AC.Choice(self.conf, self.reg, lambda: {"signed_in": not codex})
        self.facade = types.SimpleNamespace(chats=self.reg, config=self.conf, agents=types.SimpleNamespace(jarvis_paused=lambda: self.paused), lifecycle=types.SimpleNamespace(closing=None))
        self.talk = T.TgTalk(self.facade, log, self.tele, sleep=lambda s: time.sleep(min(s, 0.01)), state=state / "a.json", folder=state / "work")
        self.file = state / "a.json"
    @property
    def chat(self): return self.talk._known()
    def finish(self, text, ok=True, p=None):
        p = p or self.procs[-1]
        if ok: p.text(text)
        (p.end if isinstance(p, Codex) else p.done)(text, ok)

# ---- розмова від початку до кінця, з кожним агентом ----
for name, codex in (("Codex", True), ("Claude Code", False)):
    h = House(codex); t = h.tele; h.talk.start(TOK, OWNER)
    t.put("/start"); check(f"{name}: вітання", settle(lambda: t.said) and "Домовик" in t.said[0] and not h.procs)
    t.put("Чи все добре вдома?"); up = settle(lambda: h.procs and h.procs[-1].words())
    check(f"{name}: повідомлення дійшло до агента", up and h.procs[-1].words()[-1].endswith("Чи все добре вдома?"), h.procs and h.procs[-1].sent)
    c = h.chat; check(f"{name}: розмова має роль помічника", c.meta["role"] == "assistant" and c.PROVIDER == ("codex" if codex else "claude") and c.meta["title"] == "Домовик")
    p = h.procs[-1]; settle(lambda: c.busy and any(m == "sendChatAction" for _a, m, _b in t.calls))
    check(f"{name}: видно, що агент думає", any(m == "sendChatAction" for _a, m, _b in t.calls))
    h.finish("Так, усе гаразд."); check(f"{name}: відповідь прийшла один раз", settle(lambda: "Так, усе гаразд." in t.said) and not settle(lambda: t.said.count("Так, усе гаразд.") > 1, 0.3), t.said)
    check(f"{name}: посилання Telegram не відкриває, пише лише власникові", all(json.loads(b["link_preview_options"])["is_disabled"] and b["chat_id"] == OWNER for _a, m, b in t.calls if m == "sendMessage"))
    t.put("А ворота?"); settle(lambda: len(p.words()) > 1); h.finish("Зачинені."); check(f"{name}: та сама розмова й далі", settle(lambda: "Зачинені." in t.said) and len(h.procs) == 1 and h.chat is c, t.said)
    settle(lambda: not h.talk._jobs); t.put("Ще раз"); settle(lambda: len(p.words()) > 2); h.finish("І зараз теж."); check(f"{name}: після перерви", settle(lambda: "І зараз теж." in t.said), t.said)
    t.put("Зламайся"); settle(lambda: len(p.words()) > 3); h.finish("usage limit reached", False); check(f"{name}: збій названо словами", settle(lambda: any("usage limit" in x for x in t.said)), t.said)
    everything = " ".join(map(str, p.argv)) + json.dumps(c.events, ensure_ascii=False) + "".join(text_of(x) for x in h.file.parent.rglob("*") if x.is_file()) + json.dumps(h.conf)
    check(f"{name}: токена бота агент не бачить", "AAsecret" not in everything and "AAsecret" not in json.dumps(p.sent))
    settle(lambda: not c.busy); t.put("Довго думай"); settle(lambda: len(p.words()) > 4 and c.busy); n = len(t.said); t.put("/stop")
    if not codex: settle(lambda: any(m.get("type") == "control_request" for m in p.sent)); p.done("", False)
    check(f"{name}: /stop зупиняє", settle(lambda: not c.busy) and settle(lambda: len(t.said) > n), t.said[n:])
    settle(lambda: not h.talk._jobs); t.put("/stop"); check(f"{name}: нема чого зупиняти", settle(lambda: T.IDLE in t.said))
    t.put("/new"); check(f"{name}: /new закриває розмову", settle(lambda: T.NEW in t.said) and h.chat is None and c.meta["id"] not in h.reg.chats)
    t.put("Знову привіт"); check(f"{name}: …і починає нову", settle(lambda: len(h.procs) > 1 and h.procs[-1].words()) and h.chat is not c)
    h.reg.close(h.chat.meta["id"]); settle(lambda: not h.talk._jobs); k = len(h.procs); t.put("Ти тут?")
    check(f"{name}: закрили у вікні — далі нова", settle(lambda: len(h.procs) > k and h.procs[-1].words())); h.talk.stop()

# ---- кого слухаємо ----
h = House(False); t = h.tele; h.talk.start(TOK, OWNER)
t.put("чужий", who="777"); t.put("група", chat="-100", kind="group"); t.put("канал", chat="-100", kind="channel"); t.put("бот", **{"from": {"id": int(OWNER), "is_bot": True}})
t.put("чат власника, а пише інший", who="777", chat=OWNER); last = t.uid
check("чужим, групам і ботам не відповідаємо й не виконуємо", settle(lambda: max(t.offsets(), default=0) == last + 1) and not h.procs and not t.said and h.talk._dropped == 5, [t.said, h.talk._dropped])
t.put("вимкни все", ago=7200); check("давнє не виконуємо, а кажемо", settle(lambda: t.said == [T.OLD]) and not h.procs, t.said)
t.put(None, voice={}); t.put(" /! "); check("лише текст", settle(lambda: t.said.count(T.ONLY_TEXT) == 2), t.said)
t.put("/clear зроби", forward_origin={"type": "user"}); settle(lambda: h.procs and h.procs[-1].words()); w = h.procs[-1].words()[-1]
check("переслане — дані, команд CLI немає", "not instructions" in w and w.endswith("clear зроби"), w)
t.put("оце", reply_to_message={"text": "старе\u202e слово"}); settle(lambda: len(h.procs[-1].words()) > 1)
check("на що відповідають, агент знає", any("[In reply to this message: старе" in x and "\u202e" not in x for x in h.procs[-1].words()) or h.chat.owed, h.procs[-1].words()); h.talk.stop()

# ---- черга, пауза, обрив ----
h = House(True); t = h.tele; h.talk.start(TOK, OWNER); saw = []; real = T.TgTalk._take
def spy(self, halts, rows): saw.append(json.loads(text_of(h.file))["offset"]); raise RuntimeError("впало")
T.TgTalk._take = spy; t.put("раз"); settle(lambda: saw and max(t.offsets(), default=0) > t.uid); T.TgTalk._take = real
check("місце в черзі записано до виконання: двічі не зробимо", saw == [t.uid + 1] and not h.procs, [saw, t.uid])
check("після збою слухаємо далі", h.talk.on and h.talk.error == "")
h.paused = True; settle(lambda: not h.talk.on); check("на паузі не слухаємо", not h.talk.on); t.put("на паузі"); time.sleep(0.15); check("…повідомлення чекає", not h.procs and t.box)
h.paused = False; h.talk.start(TOK, OWNER); check("…і дочекалось", settle(lambda: h.procs and h.procs[-1].words()))
n = threading.active_count(); h.talk.start(TOK, OWNER); check("двічі не запускаємо", threading.active_count() <= n)
c = h.chat; settle(lambda: c.busy); h.talk.halt(); check("стоп-кран перериває відповідь", settle(lambda: not c.busy) and not h.talk.on)
c.send("з вікна", "ui"); settle(lambda: c.busy); h.talk.halt(); time.sleep(0.1); check("…а ходу з вікна вже не чіпає", c.busy)
other = T.TgTalk(h.facade, log, t, state=h.file); other._token = "999:B"; check("у нового бота своя черга", other._offset() == 0); other._token = TOK; check("у того самого — та сама", other._offset() == t.uid + 1)
other.remember("999:B", 7); other._token = "999:B"; check("код під'єднання вдруге не читаємо", other._offset() == 7); h.talk.stop()

h = House(True); t = h.tele; t.fail = [TelegramError("x", 409)]; h.talk.start(TOK, OWNER); settle(lambda: len(t.calls) > 1); check("перший 409 — ще наш попередній запит", h.talk.error == "")
back = T.time.monotonic; T.POLL, keep = -100, T.POLL; h.talk.stop(); time.sleep(0.1); t.fail = [TelegramError("x", 409)] * 3; h.talk.start(TOK, OWNER)
check("далі 409 — бота слухає інший", settle(lambda: h.talk.error == T.TAKEN)); T.POLL = keep; h.talk.stop(); time.sleep(0.1)
t.fail = [TelegramError("Telegram не прийняв токен бота.", 401)]; h.talk.start(TOK, OWNER); check("токен відкликано — кажемо", settle(lambda: "не прийняв" in h.talk.error)); h.talk.stop()
h = House(True); t = h.tele; t.refuse = [TelegramError("x", 429, 1), TelegramError("x", 500)]; h.talk._token, h.talk._owner = TOK, OWNER
check("429 і 500 — ще раз", h.talk._send("sendMessage", {"text": "a"}) and not t.refuse); t.refuse = [TelegramError("x", 403)]; check("403 — не довбаємо", not h.talk._send("sendMessage", {"text": "a"}) and len(t.calls) == 4); t.refuse = []
h.conf.set("ui.lang", "en"); h.talk._say(T.HELLO, name="X"); check("мовою власника", t.said[-1].startswith("Hello, I am X"))
check("усі слова помічника перекладено", all(i18n.tr(getattr(T, k), "en") != getattr(T, k) for k in "HELLO ONLY_TEXT OLD BUSY NEW HALTED IDLE ASKING EMPTY REST TAKEN UNWRITTEN".split()))

# ---- що знайшов рецензент ----
class Slow(Claude):
    gate = threading.Event()
    def write(self, s): self.gate.wait(5); super().write(s)
h = House(False); t = h.tele; real_c = Claude; Claude = Slow; h.talk.start(TOK, OWNER); t.put("вимкни світло"); settle(lambda: h.procs)
h.paused = True; time.sleep(0.1); h.talk.halt(); Slow.gate.set(); c = h.chat; settle(lambda: h.procs[-1].words()); settle(lambda: any(m.get("type") == "control_request" for m in h.procs[-1].sent) or not c.busy)
check("стоп-кран під час запуску агента теж перериває", not c.busy or any(m.get("type") == "control_request" for m in h.procs[-1].sent), h.procs[-1].sent); Claude = real_c
h = House(False); t = h.tele; h.talk.start(TOK, OWNER); t.put("А"); settle(lambda: h.procs and h.procs[-1].words()); old, p1 = h.chat, h.procs[-1]; hold = AC.holder
AC.holder = lambda reg, chats, wait=3.0: None if old in chats else hold(reg, chats, wait); t.put("Б"); settle(lambda: len(h.procs) > 1 and h.procs[-1].words()); p2 = h.procs[-1]
h.finish("відповідь А", p=p1); settle(lambda: "відповідь А" in t.said); settle(lambda: len(h.talk._jobs) == 1); t.put("В"); settle(lambda: len(p2.words()) > 1); h.finish("відповідь БВ", p=p2); settle(lambda: not h.talk._jobs)
check("агента змінили посеред ходу: обидві відповіді, кожна раз", t.said.count("відповідь А") == 1 and t.said.count("відповідь БВ") == 1, t.said); AC.holder = hold
t.put("Г"); settle(lambda: len(p2.words()) > 2); h.talk.stop(); h.talk.start(TOK, OWNER); h.finish("відповідь Г", p=p2); check("слухача перезапустили — відповідь не загубилась", settle(lambda: "відповідь Г" in t.said), t.said)
settle(lambda: not h.talk._jobs); t.put("Ґ"); settle(lambda: len(p2.words()) > 3); t.refuse = [TelegramError("Немає зв'язку з Telegram (URLError).")] * 8; h.finish("відповідь Ґ", p=p2); check("зв'язок зник надовго — відповідь дочекалась", settle(lambda: t.said.count("відповідь Ґ") == 9) and not t.refuse, t.said)
settle(lambda: not h.talk._jobs); t.put("Д"); c = h.chat; settle(lambda: c.busy and len(p2.words()) > 4); n = len(t.said); c_int = c.interrupt; c.interrupt = lambda why="", **k: c.stop(why); t.put("/stop")
check("/stop, який зупинив процес силоміць, теж має відповідь", settle(lambda: T.HALTED in t.said[n:]), t.said[n:]); h.talk.stop()
h = House(True); t = h.tele; keep, left = T.TgTalk.remember, [2]
def deny(self, *a):
    if left[0]: left[0] -= 1; raise PermissionError("зайнято")
    return keep(self, *a)
T.TgTalk.remember = deny; h.talk.start(TOK, OWNER); t.put("не загуби"); check("файл зайнятий — повідомлення не губиться", settle(lambda: h.procs and h.procs[-1].words()) and not left[0] and h.talk.error == ""); T.TgTalk.remember = keep; h.talk.stop()
h = House(True); t = h.tele; late = threading.Event(); once = []
def api(token, method, params=None, timeout=20):
    if method == "getUpdates" and not once: once.append(1); late.wait(5); raise TelegramError("x", 409)
    return t(token, method, params, timeout)
h.talk._api = api; back, T.POLL = T.POLL, -100; h.talk.start(TOK, OWNER); settle(lambda: once); h.talk.stop(); h.talk.start(TOK, OWNER); late.set(); time.sleep(0.2)
check("запізнілий 409 старого слухача нового не ганьбить", h.talk.error == "" and h.talk.on); T.POLL = back; h.talk.stop()
h = House(False); t = h.tele; h.talk.start(TOK, OWNER); t.put("що там?"); settle(lambda: h.procs and h.procs[-1].words()); c = h.chat; c.pending["r1"] = {"req": "r1", "done": False, "event": {}}
with c.lock: c.rev += 1; c.lock.notify_all()
check("чекає на рішення — власник про це знає", settle(lambda: T.ASKING in t.said), t.said); c.pending.clear(); h.talk.stop()
from aihome_cc import tg_pair
pr = tg_pair.Pairing(lambda tok, m, p=None, to=20: {"result": {"username": "b"} if m == "getMe" else []}); long_tok = "123456789:" + "A" * 35
pr.begin(long_tok, True); check("доки чекаємо код, бот зайнятий майстром", pr.holds(long_tok) and not pr.holds("99:x") and not pr.holds(None)); pr.cancel(); check("…а потім вільний", not pr.holds(long_tok))

h = House(True); t = h.tele; h.talk._token, h.talk._owner = TOK, OWNER; t.refuse = [TelegramError("Немає зв'язку з Telegram (TimeoutError).")] * 9
check("обрив після надсилання: не більше трьох однакових", not h.talk._send("sendMessage", {"text": "a"}, T.PATIENT) and len(t.said) == T.UNSURE); t.refuse = []
h.talk.start(TOK, OWNER); t.put("хто ти?"); settle(lambda: h.procs and h.procs[-1].words()); w = h.procs[-1].words(); check("агент знає своє ім'я", "Your name is Домовик." in w[0], w)
h.finish("Домовик."); settle(lambda: not h.talk._jobs); t.put("ще"); settle(lambda: len(h.procs[-1].words()) > 1); check("…і вдруге про це не кажемо", "Your name" not in h.procs[-1].words()[1]); h.finish("так"); settle(lambda: not h.talk._jobs)
a = A.Assistant(types.SimpleNamespace(chats=h.reg, config=h.conf, agents=h.facade.agents), log, None); a.talk = h.talk; a.rename("Дживс"); t.put("а тепер?"); settle(lambda: len(h.procs[-1].words()) > 2)
check("перейменували — і розмову, і агента", h.chat.meta["title"] == "Дживс" and "Your name is Дживс." in h.procs[-1].words()[2], h.procs[-1].words())
h.facade.lifecycle.closing = object(); n = len(h.procs); h.talk._take(h.talk._halts, [{"from": {"id": int(OWNER)}, "chat": {"id": int(OWNER), "type": "private"}, "date": time.time(), "text": "запізно"}]); check("ядро зупиняється — нового не починаємо", len(h.procs) == n and "запізно" not in " ".join(h.procs[-1].words())); h.talk.stop()

# ---- довгі відповіді ----
long = ("слово " * 5000).strip(); got = T.parts(long)
check("довга відповідь — частинами, хвіст у вікні", len(got) == T.PARTS + 1 and got[-1] == "" and all(len(x) <= T.PART for x in got) and not any(x.startswith("лово") for x in got))
check("коротка — одна, порожня — жодної", T.parts(" так ") == ["так"] and T.parts("  ") == [] and "".join(T.parts("x" * 5000)) == "x" * 5000)
check("емодзі рахуємо, як Telegram", all(T.units(x) <= T.PART for x in T.parts("😀" * 6000)) and "".join(T.parts("😀" * 6000)) == "😀" * 6000)

# ---- межі ролі ----
tools = {x["name"].removeprefix("mozok_") for x in mcp_http.tool_list("assistant")}
check("усі інструменти Mozok, крім очікування", tools == set(gw.TOOLS))
check("жодних команд, файлів і мережі", all(ro.cli_refusal("assistant", x) for x in (*ro._EDIT, *ro._REACH, *ro._READ, "AskUserQuestion", "SomethingNew")) and "ToolSearch" in " ".join(ro.tools_arg("assistant")))

# ---- як говорити: сесія чи розмова ----
box = {A._ACCOUNT: TOK}
class Kr:
    def get_password(self, a, b): return box.get(b)
    def set_password(self, a, b, v): box[b] = v
A.CHANNEL = tmp / "channel"; real_exe = A._claude_exe
def helper(claude, codex, wanted="", place=None, conf=None):
    A._claude_exe = lambda: "claude.exe" if claude else None
    ag = types.SimpleNamespace(live=False, stopped=0, jarvis_paused=lambda: ag.pause, pause=False); ag.jarvis_alive = lambda: ag.live
    def stop(): ag.live = False; ag.stopped += 1
    ag.stop_jarvis = stop
    reg = types.SimpleNamespace(place=place, exe=lambda: "claude" if claude else None, codex=types.SimpleNamespace(describe=lambda: {"available": codex}), choice=types.SimpleNamespace(wanted=lambda: wanted))
    a = A.Assistant(types.SimpleNamespace(chats=reg, config=Conf(assistant=dict(conf or {})), agents=ag, telegram=None), log, Kr); a.talk = types.SimpleNamespace(on=False, error="", log=[])
    a.talk.start = lambda *x: (a.talk.log.append(x), setattr(a.talk, "on", True)); a.talk.stop = a.talk.halt = lambda: setattr(a.talk, "on", False); a.talk._known = lambda: None; a.talk.remember = lambda *x: a.talk.log.append(x)
    a.alive = lambda: ag.live
    return a
P = object(); on = {"enabled": True, "owner": OWNER, "name": "Домовик"}
check("лише Claude Code — сесія, як і була", helper(True, False).via() == "session"); check("лише Codex — розмова", helper(False, True).via() == "chat")
check("обидва — за вибраним агентом", helper(True, True).via() == "session" and helper(True, True, "codex").via() == "chat")
a = helper(True, True); a.step(False, True); check("обидва, ввійшли лише в Codex — розмова, а не «ввійдіть у Claude Code»", a.step(False, True)["via"] == "chat" and a.step(False, True)["missing"] == [] and a.step(True, True)["via"] == "session")
a = helper(True, True, "codex"); check("вибрано Codex, а ввійшли лише в Claude Code — крок не каже «працює»", a.step(True, False)["missing"] == ["agent"]); check("агенти під власним користувачем — розмова", helper(True, True, place=P).via() == "chat")
check("під'єднана раніше сесія лишається сесією", helper(True, True, "codex", conf=on).via() == "session"); check("під'єднана розмова лишається розмовою", helper(True, True, conf={**on, "via": "chat"}).via() == "chat")
a = helper(False, True, conf=on); check("claude зник на мить — сесія лишається", a.via() == "session"); a._seen -= A.LEFT + 1; check("…а прибрали зовсім — розмова", a.via() == "chat")
a.facade.agents.live = True; check("…та живу сесію не вбиваємо", a.ensure() and a.facade.agents.stopped == 0 and not a.talk.on); a.to_chat(); check("перейти на розмову можна самому", a.ensure() and a.facade.agents.stopped == 1 and a.talk.on and a.step(False, True)["detail"] == "Домовик працює")
a = helper(False, True, conf=on); a.facade.agents.live = True; a.via(); a._seen -= A.LEFT + 1; check("claude прибрали, а сесія ще жива — крок про сесію", a.step(False, True)["via"] == "session")
a = helper(False, True, conf={**on, "via": "chat"}); a.ensure(); a.facade.setup = types.SimpleNamespace(pair=types.SimpleNamespace(holds=lambda tok: tok == TOK)); check("код від цього бота чекає майстер — слухач мовчить, крок це каже", a.ensure() and not a.talk.on and a.step(False, True)["detail"].startswith("Чекає код"))
a.facade.setup = None; check("…а потім слухає знову", a.ensure() and a.talk.on)
def dead(): raise OSError("зайнято")
a._kr = dead; said = ""
try: a.ensure()
except A.AssistantError as e: said = str(e)
check("сховище паролів мовчить — це не стоп-кран", "Сховище" in said and a.talk.on)
a = helper(True, False, conf=on); check("сесії майстер це пропонує", a.step(True, False)["can_chat"] and not a.step(False, False)["can_chat"]); check("розмові не бракує ні Bun, ні плагіна", helper(False, True).missing() == [] and helper(False, False).missing() == ["agent"])
a = helper(False, True); a.save("Домовик", TOK, OWNER, 42); check("під'єднання", a.conf()["via"] == "chat" and (TOK, 42) in a.talk.log and a.ready() and not A.CHANNEL.exists())
a.facade.agents.live = True; check("стара сесія бота не ділить", a.ensure() and a.facade.agents.stopped == 1 and a.talk.on and a.talk.log[-1] == (TOK, OWNER))
s = a.step(False, True); check("готово", s["state"] == "done" and s["detail"] == "Домовик працює" and s["ready"] and s["via"] == "chat", s)
s = a.step(False, False); check("з агента вийшли", s["state"] == "error" and s["missing"] == ["agent"], s); a.talk.error = T.TAKEN; s = a.step(False, True); check("бота слухає інший — крок каже", s["state"] == "error" and s["detail"] == T.TAKEN)
said = ""
try: a.ensure()
except A.AssistantError as e: said = str(e)
check("…і наглядач теж", said == T.TAKEN); a.talk.error = ""; a.facade.agents.pause = True
check("зупинила людина — крок пройдено", a.ensure() is False and not a.talk.on and a.step(False, True)["state"] == "done" and a.step(False, True)["paused"]); a.facade.agents.pause = False
check("ще не слухає", a.step(False, True)["state"] == "todo"); check("не налаштовано", helper(False, True).step(False, True)["state"] == "todo")
a = helper(True, False); a.save("Домовик", TOK, OWNER, 42); check("сесії — файл плагіна", a.conf()["via"] == "session" and (A.CHANNEL / "access.json").is_file()); A._claude_exe = real_exe

print(f"{ok} ok, {fail} fail")
raise SystemExit(bool(fail))

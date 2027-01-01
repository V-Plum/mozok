"""Голосові звернення (AH-196): налаштування, шлях до помічника й до розмови, хук сесії, текст для озвучення, API."""
import io, json, logging, pathlib, tempfile, threading, time, types, wave
import _env  # noqa: F401
from aihome_cc import voice as v, speech, agent_status

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refuses(fn, *a, has="", **kw):
    try: fn(*a, **kw)
    except (v.VoiceError, speech.SpeechError) as e: return has.lower() in str(e).lower()
    return False

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
tmp = pathlib.Path(tempfile.mkdtemp())
def wav(sec=1.0, rate=16000, width=2):
    b = io.BytesIO()
    with wave.open(b, "wb") as w: w.setnchannels(1); w.setsampwidth(width); w.setframerate(rate); w.writeframes(b"\0" * int(sec * rate) * width)
    return b.getvalue()

# ---- підставні сервіси ----
class Stt(speech.Provider):
    id, title = "fake", "Підставний"; heard = "яка погода надворі"; calls = []
    def engines(self, lang): return [{"id": "e1", "title": "Перший"}]
    def hear(self, wav, lang, engine, hints): Stt.calls.append((len(wav), lang, engine, hints)); return Stt.heard
class Keyed(Stt):
    id, title, needs_key = "keyed", "З ключем", True
class Tts(speech.Provider):
    id, title = "fake", "Підставний"; said = []; broken = False
    def engines(self, lang): return [{"id": "t1", "title": "Голос"}]
    def voices(self, engine, lang): return [{"id": "polina", "title": "Поліна"}]
    def say(self, text, lang, engine, voice):
        if Tts.broken: raise speech.SpeechError("Сервіс мови не відповідає.")
        Tts.said.append((text, lang, engine, voice)); return b"RIFFaudio", "audio/wav"
speech.STT.clear(); speech.TTS.clear(); speech.STT.update(fake=Stt, keyed=Keyed); speech.TTS.update(fake=Tts)

class Keys:
    def __init__(self): self.d = {}
    def set_password(self, s, a, p): self.d[a] = p
    def get_password(self, s, a): return self.d.get(a)
    def delete_password(self, s, a): del self.d[a]
class Conf:
    def __init__(self): self.d = {}
    def get(self, k, d=None):
        cur = self.d
        for p in k.split("."):
            if not isinstance(cur, dict) or p not in cur: return d
            cur = cur[p]
        return cur
    def set(self, k, val):
        cur = self.d; parts = k.split(".")
        for p in parts[:-1]: cur = cur.setdefault(p, {})
        cur[parts[-1]] = val
class Agents:
    def __init__(self): self.name, self.alive, self.typed, self.answer = "Jarvis", True, [], "Надворі **мінус два**."
    def helper_name(self): return self.name
    def jarvis_alive(self): return self.alive
    def _call(self, path, body=None):
        self.typed.append(body["data"])
        if body["data"] == "\r" and self.answer is not None:      # сесія відповіла: Claude Code викликає хук Stop
            threading.Timer(0.05, lambda: agent_status.voice_reply("jarvis", {"hook_event_name": "Stop", "last_assistant_message": self.answer}, time.time())).start()
class Chat:
    PROVIDER = "claude"
    def __init__(self): self.lock = threading.Condition(); self.seq = 0; self.busy = False; self.events = []; self.sent = []; self.meta = {"id": "c1"}; self.script = None; self.pending = []; self.replays = True; self.rev = 0; self.owed = []; self.proc = 1
    def add(self, *rows):                                      # події, як їх пише chats.py
        with self.lock:
            for kind, kw in rows: self.seq += 1; self.events.append({"seq": self.seq, "kind": kind, **kw})
            self.rev += 1; self.lock.notify_all()
    def send(self, text, by):
        self.sent.append((text, by)); self.add(("user", {"text": text, "by": by, **({"queued": True} if self.busy else {})}))
        if self.busy: return
        for kind, kw in self.script or [("text", {"text": "Чернетка"}), ("tool", {"name": "x"}), ("text", {"text": "У вітальні 21 градус."}), ("result", {"ok": True})]:
            self.seq += 1; self.events.append({"seq": self.seq, "kind": kind, **kw})
    def wait(self, after, rev, timeout):
        with self.lock:
            if self.rev == rev: self.lock.wait(min(timeout, 0.1))
        return {"rev": self.rev, "events": [e for e in self.events if e["seq"] > after], "pending": self.pending}
class Chats:
    codex = None
    def __init__(self): self.chats = {}; self.made = []
    def exe(self): return "claude.exe"
    def save(self): pass
    def create(self, title, role="", cwd="", budget=None):
        c = Chat(); c.meta = {"id": "c1" if not role else f"q{len(self.made)}", **({"role": role, "cwd": cwd, "title": title} if role else {})}; self.chats[c.meta["id"]] = c; self.made.append(title); return c
class Journal:
    def __init__(self): self.rows = []
    def add(self, *a): self.rows.append(a)

agent_status.DIR = tmp / "agents"; agent_status.DIR.mkdir()
f = types.SimpleNamespace(config=Conf(), agents=Agents(), chats=Chats(), journal=Journal(), home=types.SimpleNamespace(configured=lambda: False))
keys = Keys()
vo = v.Voice(f, log, keyring_fn=lambda: keys, state=tmp / "agents")
def done(t, limit=5):
    end = time.time() + limit; st = t.state if hasattr(t, "state") else t["state"]; tid = t.id if hasattr(t, "id") else t["id"]
    while time.time() < end:
        p = vo.turn(tid, st, 1)
        if p["state"] in ("done", "failed"): return p
        st = p["state"]
    return p

# ---- налаштування ----
check("типово вимкнено", refuses(vo.submit, "ПК", "ui", text="привіт", has="вимкнено"))
d = vo.save({"enabled": True, "stt": {"provider": "fake"}, "tts": {"provider": "fake", "engine": "t1", "voice": "polina"}, "words": [" Znimok ", ""]}, True)
check("збережено", d["enabled"] and d["target"] == "helper" and d["stt"]["provider"] == "fake" and d["tts"]["voice"] == "polina" and d["words"] == ["Znimok"])
check("адресати й сервіси", [t["id"] for t in d["targets"]] == ["helper", "chat"] and d["stt"]["providers"][0]["engines"][0]["id"] == "e1" and d["tts"]["providers"][-1]["id"] == "none" and d["tts"]["providers"][0]["voices"][0]["id"] == "polina")
check("ключ лише з сервера", refuses(vo.save, {"provider": "keyed", "key": "sk-secret"}, False, has="лише власник") and not keys.d)
vo.save({"provider": "keyed", "key": " sk-secret "}, True)
blob = json.dumps(vo.describe(), ensure_ascii=False) + json.dumps(f.config.d)
check("ключ у сховищі й ніде більше", keys.d == {"speech:keyed": "sk-secret"} and "sk-secret" not in blob and next(p for p in vo.describe()["stt"]["providers"] if p["id"] == "keyed")["has_key"])
check("ключ не тому сервісу", refuses(vo.save, {"provider": "fake", "key": "x"}, True, has="не потрібен"))
check("погані значення", refuses(vo.save, {"target": "root"}, True) and refuses(vo.save, {"stt": {"provider": "nope"}}, True) and refuses(vo.save, {"reply_chars": 5}, True) and refuses(vo.save, {"language": "ukr"}, True))
check("зміна сервісу скидає рушій і голос", vo.save({"tts": {"provider": "none"}}, True)["tts"]["engine"] == "" and vo.save({"tts": {"provider": "fake", "engine": "t1", "voice": "polina"}}, True)["tts"]["voice"] == "polina")
check("словник для розпізнавання", vo.hints()[:3] == ["Mozok", "Home Assistant", "Jarvis"] and "Znimok" in vo.hints())

# ---- помічник у терміналі ----
t = vo.submit("OFFICE-PC\x1b[2J", "web:OFFICE-PC", audio=wav()); p = done(t)
check("запис → текст → помічник → голос", p["state"] == "done" and p["heard"] == "яка погода надворі" and p["reply"] == "Надворі мінус два." and p["audio"] and vo.audio(t.id) == (b"RIFFaudio", "audio/wav"))
line = f.agents.typed[0]
check("у термінал — один рядок із позначкою", f.agents.typed[1] == "\r" and line.startswith("яка погода надворі") and "not verified" in line and "OFFICE-PC" in line and not any(ord(c) < 32 for c in line))
check("розпізнаванню передано мову, рушій і словник", Stt.calls[-1][1:3] == ("uk-UA", "e1") and "Jarvis" in Stt.calls[-1][3])
check("озвучено обраним голосом", Tts.said[-1] == ("Надворі мінус два.", "uk-UA", "t1", "polina"))
check("позначку прибрано, у журналі без тексту", not (tmp / "agents" / "jarvis.voice.json").exists() and f.journal.rows[-1][1] == "voice.turn" and "погода" not in json.dumps(f.journal.rows[-1], ensure_ascii=False))
agent_status.voice_reply("jarvis", {"hook_event_name": "Stop", "last_assistant_message": "таємне"}, time.time())
check("поза зверненням хук нічого не пише", not list((tmp / "agents").glob("*.voice.json")))
f.agents.alive = False; check("помічник не запущений", done(vo.submit("ПК", "ui", text="агов"))["error"].startswith("Jarvis зараз не запущений")); f.agents.alive = True
f.agents.answer = None; f.config.set("voice.timeout", 0.6); p = done(vo.submit("ПК", "ui", text="агов"))
check("не відповів вчасно", p["state"] == "failed" and "не відповів" in p["error"]); f.config.set("voice.timeout", 120)
f.agents.answer = "  "; check("порожня відповідь", "без відповіді" in done(vo.submit("ПК", "ui", text="агов"))["error"]); f.agents.answer = "Так."
Stt.heard = "  "; check("тиша", "Не розчув" in done(vo.submit("ПК", "ui", audio=wav()))["error"]); Stt.heard = "увімкни світло"
check("не WAV, задовгий, порожній", refuses(vo.submit, "ПК", "ui", audio=b"mp3...", has="WAV") and refuses(vo.submit, "ПК", "ui", audio=wav(95, 8000), has="задовгий") and refuses(vo.submit, "ПК", "ui", text=" ", has="Порожнє")
      and refuses(vo.submit, "ПК", "ui", audio=wav(1, 16000, 1), has="16 біт"))
Tts.broken = True; p = done(vo.submit("ПК", "ui", text="агов")); check("голос не вдався — текст лишається", p["state"] == "done" and p["reply"] == "Так." and not p["audio"] and p["error"]); Tts.broken = False
# одне звернення за раз
f.agents.answer = None; f.config.set("voice.timeout", 1.0); t1 = vo.submit("ПК", "ui", text="перше")
f.config.set("voice.timeout", 120); t2 = vo.submit("ПК", "ui", text="друге"); time.sleep(0.7)
check("друге чекає на перше (AH-241)", vo.turn(t2.id)["state"] == "queued" and vo.turn(t1.id)["state"] == "thinking" and not any("друге" in x for x in f.agents.typed))
f.agents.answer = "Так."; more = [vo.submit("ПК", "ui", text=f"ще {i}") for i in range(2)]
check("черга не безмежна", refuses(vo.submit, "ПК", "ui", text="зайве", has="Забагато") and done(vo.submit("ПК", "ui", say="проба"))["audio"])
check("перше не дочекалося, друге дістало відповідь", done(t1)["state"] == "failed" and done(t2)["reply"] == "Так.")
check("порядок черги", [done(x)["reply"] for x in more] == ["Так."] * 2 and [x.split("  ")[0] for x in f.agents.typed if x[:3] in ("дру", "ще ")] == ["друге", "ще 0", "ще 1"] and not vo._line)
# помічник зайнятий своїм ходом: звернення набирають лише після нього
def busy(**kw): (tmp / "agents" / "jarvis.json").write_text(json.dumps({"working": True, "updated": time.time(), **kw}), encoding="utf-8")
busy(); n = len(f.agents.typed); t = vo.submit("ПК", "ui", text="почекай"); time.sleep(0.4)
check("помічник у ході — звернення в черзі", vo.turn(t.id)["state"] == "queued" and len(f.agents.typed) == n and not (tmp / "agents" / "jarvis.voice.json").exists())
busy(working=False); check("помічник звільнився", done(t)["reply"] == "Так." and len(f.agents.typed) == n + 2)
busy(attention={"type": "permission_prompt", "text": "?"}); n = len(f.agents.typed); p = done(vo.submit("ПК", "ui", text="так"))
check("голос не відповідає на запит дозволу в терміналі", "чекає на вашу відповідь" in p["error"] and len(f.agents.typed) == n)
st = {}; [agent_status.apply_hook(st, x, 1.0) for x in ({"hook_event_name": "UserPromptSubmit"}, {"hook_event_name": "SubagentStart", "agent_id": "a1"}, {"hook_event_name": "Stop"})]; f.config.set("voice.timeout", 0.5)
busy(**st); p = done(vo.submit("ПК", "ui", text="так")); check("фоновий субагент ще працює — не набираємо", not st["working"] and "фонову роботу" in p["error"] and len(f.agents.typed) == n)
busy(working=False, tasks=[{"id": "w1", "type": "workflow"}]); p = done(vo.submit("ПК", "ui", text="так")); check("і сценарій теж", "фонову роботу" in p["error"] and len(f.agents.typed) == n)
agent_status.apply_hook(st, {"hook_event_name": "Notification", "notification_type": "permission_prompt"}, 2.0); busy(**st); p = done(vo.submit("ПК", "ui", text="так")); check("запит дозволу поза ходом", "чекає на вашу відповідь" in p["error"] and len(f.agents.typed) == n)
(tmp / "agents" / "jarvis.json").write_text("{", encoding="utf-8"); p = done(vo.submit("ПК", "ui", text="так")); check("стан не прочитати — не набираємо", "ще зайнятий" in p["error"] and len(f.agents.typed) == n)
f.config.set("voice.timeout", 0.5); busy(); p = done(vo.submit("ПК", "ui", text="агов")); check("помічник не звільнився вчасно", "ще зайнятий" in p["error"] and len(f.agents.typed) == n); f.config.set("voice.timeout", 120)
f.config.set("voice.timeout", 0.5); busy(updated=time.time() - 9999); n = len(f.agents.typed); p = done(vo.submit("ПК", "ui", text="так")); f.config.set("voice.timeout", 120)
check("скільки б сесія не мовчала — посеред ходу не набираємо", "ще зайнятий" in p["error"] and len(f.agents.typed) == n)
busy(working=False, tasks=[{"id": "b1", "type": "shell"}]); check("фонова команда не заважає", done(vo.submit("ПК", "ui", text="агов"))["reply"] == "Так.")
st = {}; [agent_status.apply_hook(st, {"hook_event_name": x}, 1.0) for x in ("UserPromptSubmit", "Interrupt")]; busy(**st); check("Esc звільняє чергу", done(vo.submit("ПК", "ui", text="агов"))["reply"] == "Так.")
f.agents.answer = None; t = vo.submit("ПК", "ui", text="агов"); time.sleep(0.7); agent_status.voice_reply("jarvis", {"hook_event_name": "StopFailure"}, time.time())
check("хід обірвався — сказати одразу", "не зміг завершити хід" in done(t)["error"]); f.agents.answer = "Так."
busy(working=False, attention={"type": "idle_prompt"}); check("помічник просто чекає", done(vo.submit("ПК", "ui", text="агов"))["reply"] == "Так."); (tmp / "agents" / "jarvis.json").unlink()
p = done(vo.submit("ПК", "ui", text="скажи без голосу", speak=False)); check("лише текст (для Home Assistant)", p["state"] == "done" and p["reply"] == "Так." and not p["audio"])
n = len(f.agents.typed); p = done(vo.submit("ПК", "ui", say="Перевірка **голосу**")); check("перевірка голосу агента не турбує", p["audio"] and p["reply"] == "Перевірка голосу" and len(f.agents.typed) == n)

# ---- розмова ----
vo.save({"target": "chat"}, True); p = done(vo.submit("Ноутбук", "web:Ноутбук", text="скільки у вітальні"))
c = f.chats.chats["c1"]
check("розмова «Голос»: остання відповідь ходу", p["reply"] == "У вітальні 21 градус." and f.chats.made == ["Голос"] and f.config.get("voice.chat") == "c1" and c.sent[0][1] == "voice:Ноутбук" and "not verified" in c.sent[0][0])
done(vo.submit("Ноутбук", "ui", text="ще раз")); check("та сама розмова вдруге", f.chats.made == ["Голос"] and len(c.sent) == 2)
vo.save({"reply_chars": 400}, True); check("зміна налаштувань розмови не губить", f.config.get("voice.chat") == "c1"); vo.save({"reply_chars": 500}, True)
# ---- рівень «запитання» (AH-325) ----
vo.save({"target": "helper"}, True); n, typed = len(c.sent), len(f.agents.typed); t = vo.submit("HA", "web:HA", text="що вдома", speak=False, guest="s1"); p = done(t); q = next(x for x in f.chats.chats.values() if x.meta.get("guest") == "s1")
check("запитання: ні в термінал помічника, ні в розмову власника", p["reply"] == "У вітальні 21 градус." and len(c.sent) == n and len(f.agents.typed) == typed and q.meta["role"] == "voice" and len(q.sent) == 1)
check("чужого звернення такий пристрій не бачить", refuses(vo.turn, t.id, guest="s2") and vo.turn(t.id, guest="s1")["state"] == "done" and refuses(vo.turn, vo.submit("ПК", "ui", say="проба").id, guest="s1"))
done(vo.submit("HA", "web:HA", text="ще", speak=False, guest="s1")); vo.save({"reply_chars": 500}, True); check("та сама розмова й далі", len(q.sent) == 2 and f.chats.made[-1] == "Голос: HA")
done(vo.submit("HA", "web:HA", text="що питали до мене", speak=False, guest="s2")); check("інший пристрій — інша розмова", len(q.sent) == 2 and sum(x.meta.get("role") == "voice" for x in f.chats.chats.values()) == 2)
check("тека розмови порожня й не дім", pathlib.Path(q.meta["cwd"]).is_dir() and not any(pathlib.Path(q.meta["cwd"]).iterdir()) and pathlib.Path(q.meta["cwd"]).name == "voice_ask")
c.meta["guest"] = "s1"; q.meta["cwd"] = "C:/elsewhere"; done(vo.submit("HA", "web:HA", text="ще", speak=False, guest="s1")); check("підмінений запис не пускає ні в розмову власника, ні в чужу теку", len(c.sent) == n and len(q.sent) == 2); c.meta.pop("guest"); q.meta["guest"] = ""
q = next(x for x in f.chats.chats.values() if x.meta.get("guest") == "s1"); done(vo.submit("HA", "web:HA", text=" /config language=x", speak=False, guest="s1"))
check("скісна риска — не команда CLI: до агента йде спершу примітка, і саме так", q.sent[-1][0] == v.NOTE.format(device="HA") + "\n\nconfig language=x" and "Не розчув" in done(vo.submit("HA", "web:HA", text="//", speak=False, guest="s1"))["error"])
q.script = [("text", {"text": "думаю"})]; jam = [vo.submit("HA", "web:HA", text=f"г{i}", speak=False, guest="s1") for i in range(4)]
check("його черга власникові не заважає", refuses(vo.submit, "HA", "web:HA", text="г", guest="s1", has="Забагато") and done(vo.submit("ПК", "ui", text="агов"))["reply"] == "Так.")
own = vo.submit("ПК", "ui", say="лишись"); f.config.set("voice.timeout", 0.1); q.script = [("error", {"text": "ні"})]; q.add(("error", {"text": "ні"})); [done(x) for x in jam]
vo._asked.clear()
for i in range(25): done(vo.submit("HA", "web:HA", text=f"ж{i}", speak=False, guest="s1"))
check("і звернень його не витісняє", vo.turn(own.id)["state"] == "done"); vo._asked += [(time.time(), "s1")] * 60
check("запитань за годину — не безмежно, і межа в кожного своя", refuses(vo.submit, "HA", "web:HA", text="г", guest="s1", has="за годину") and vo.submit("HA", "web:HA", text="г", speak=False, guest="s2")); f.config.set("voice.timeout", 120); vo.save({"target": "chat"}, True)
c.script = [("error", {"text": "Claude Code завершився посеред ходу (код 1)."})]; check("помилка агента", "завершився" in done(vo.submit("ПК", "ui", text="х"))["error"])
c.script = [("tool", {"name": "mozok_restart"})]; c.pending = ["r1"]; check("агент просить дозволу", "просить дозволу" in done(vo.submit("ПК", "ui", text="х"))["error"]); c.pending = []; c.script = None
# агент у ході (AH-241): звернення — у черзі розмови
def mine(): return next(e["seq"] for e in reversed(c.events) if e["kind"] == "user")
def queued(text):
    n = len(c.sent); t = vo.submit("ПК", "ui", text=text)
    while len(c.sent) == n or t.state != "queued": time.sleep(0.01)
    return t
c.busy = True; t = queued("котра година"); c.add(("text", {"text": "Чужа відповідь"}), ("error", {"text": "чужа помилка"}), ("result", {"ok": True})); time.sleep(0.2)
check("чужий хід — не відповідь", vo.turn(t.id)["state"] == "queued")
c.add(("taken", {"of": mine()}), ("text", {"text": "Дев'ята."}), ("result", {"ok": True})); check("відповідь — після взяття з черги", done(t)["reply"] == "Дев'ята.")
t = queued("а завтра"); c.add(("text", {"text": "Досі чуже"}), ("taken", {"of": mine()}), ("result", {"ok": True})); check("сказане до взяття не озвучується", "без відповіді" in done(t)["error"])
t = queued("ще"); c.add(("dropped", {"of": [mine()]})); check("агента зупинили", "зупинено раніше" in done(t)["error"])
c.pending = ["r1"]; p = done(vo.submit("ПК", "ui", text="і ще")); check("чужий хід чекає дозволу — сказати про це", p["state"] == "done" and "чекає на ваш дозвіл" in p["reply"]); c.pending = []
t = queued("ліміт"); c.add(("result", {"ok": False, "text": "Ліміт вичерпано."})); c.busy = False; check("наш хід навіть не почався", done(t)["error"] == "Ліміт вичерпано."); c.busy = True
c.replays = False; t = queued("старий CLI"); c.add(("text", {"text": "Чуже"}), ("result", {"ok": True}), ("text", {"text": "Наше"}), ("result", {"ok": True})); check("CLI без підтверджень", done(t)["reply"] == "Наше"); c.replays = True
f.config.set("voice.timeout", 0.4); p = done(vo.submit("ПК", "ui", text="довго")); check("не взяв вчасно — звернення в черзі, а не помилка", p["state"] == "done" and "в черзі" in p["reply"] and p["audio"] and "довго" in c.sent[-1][0])
f.config.set("voice.language", "en-US"); check("те саме мовою голосу", "in the queue" in done(vo.submit("ПК", "ui", text="long"))["reply"]); f.config.set("voice.language", "uk-UA")
n = len(c.sent); a, b = vo.submit("ПК", "ui", text="раз"), vo.submit("ПК", "ui", text="два"); done(a); check("обидва дійшли до розмови по порядку", "в черзі" in done(b)["reply"] and [x[0].split("\n")[-1] for x in c.sent[n:]] == ["раз", "два"])
f.config.set("voice.timeout", 120); c.busy = False
f.agents.name = None; vo.save({"target": "chat"}, True); check("без помічника адресат — розмова", [t["id"] for t in vo.describe()["targets"]] == ["chat"])

# ---- справжня розмова (chats.Chat) із підставним CLI ----
import queue
from aihome_cc import chats as ch
class Pipe:
    def __init__(self): self.q = queue.Queue()
    def __iter__(self): return self
    def __next__(self):
        x = self.q.get()
        if x is None: raise StopIteration
        return x
class Proc:
    def __init__(self, *_): self.stdout, self.stderr, self.sent, self.code = Pipe(), Pipe(), [], None; self.stdin = self; procs.append(self)
    def write(self, x): self.sent.append(json.loads(x))
    def flush(self): pass
    def poll(self): return self.code
    def wait(self):
        while self.code is None: time.sleep(0.01)
        return self.code
    def kill(self): self.code = -9; self.stdout.q.put(None); self.stderr.q.put(None)
    def out(self, **m): self.stdout.q.put(json.dumps(m) + "\n")
    def took(self): self.out(**[m for m in self.sent if m["type"] == "user"][-1], isReplay=True)
    def says(self, text): self.out(type="assistant", message={"content": [{"type": "text", "text": text}]}); self.out(type="result", subtype="success", is_error=False)
procs = []; f.chats = ch.ChatRegistry(log, state=tmp / "real", exe=lambda: "claude.exe", spawn=Proc, reaper=False); f.config.set("voice.chat", None)
def real(text):
    n = r.seq; t = vo.submit("ПК", "ui", text=text); end = time.time() + 5
    while time.time() < end and not any(e["kind"] == "user" and e["seq"] > n for e in list(r.events)): time.sleep(0.01)
    time.sleep(0.1); return t
r = f.chats.create("Голос", str(tmp)); f.config.set("voice.chat", r.meta["id"])
r.send("набране", "ui"); procs[-1].took(); t = real("голосом"); check("справжня черга", vo.turn(t.id)["state"] == "queued")
procs[-1].says("Чуже."); time.sleep(0.1); procs[-1].took(); procs[-1].says("Наше."); check("відповідь на наше", done(t)["reply"] == "Наше.")
t = real("довго думай"); procs[-1].took(); time.sleep(0.2); r.stop("Зупинено"); t0 = time.time(); p = done(t); check("агента зупинили під час відповіді", "зупинено" in p["error"] and time.time() - t0 < 4)
t = real("перше після запуску"); r.stop("Зупинено"); t0 = time.time(); p = done(t); check("зупинили, доки CLI ще нічого не підтвердив", "зупинено" in p["error"] and time.time() - t0 < 4)
r.send("набране", "ui"); procs[-1].took(); t = real("голосом у чергу"); procs[-1].kill(); p = done(t); check("CLI впав — причина, а не «зупинено»", p["error"] and "зупинено" not in p["error"] or print("  ", p))
r.send("набране", "ui"); [r.send(f"черга {i}", "ui") for i in range(3)]; n = r.seq; check("агент стоїть — нових звернень не накопичуємо", "Забагато" in done(vo.submit("ПК", "ui", text="ще одне"))["error"] and r.seq == n); r.stop("x")

# ---- текст для озвучення ----
s = v.spoken("## Стан\n- **Світло** у `kitchen` увімкнено\n- Див. [журнал](http://x/y) та https://example.com/z\n```\ncode\n```\nУсе гаразд!", 500)
check("без розмітки", s == "Стан. Світло у kitchen увімкнено. Див. журнал та. Усе гаразд!")
long = "Перше речення. " * 40; s = v.spoken(long, 120); check("обрізано по реченню", len(s) <= 120 and s.endswith("речення."))
check("одне довге слово-речення", v.spoken("а" * 50 + " " + "б" * 300, 100).endswith("…"))
check("немає такого звернення", refuses(vo.turn, "vt_nope") and refuses(vo.audio, "vt_nope"))

# ---- постачальники: формат запитів ----
import importlib; importlib.reload(speech)
sent = {}
def fake_http(method, url, headers, body, timeout=45, who=""):
    sent.update(method=method, url=url, headers=headers, body=body)
    return (json.dumps({"text": "привіт", "result": "success", "steps": [{"type": "model_output", "content": [{"type": "text", "text": "привіт Mozok"}]}]}).encode(), "application/json")
speech._http = fake_http
link = types.SimpleNamespace(configured=lambda: True, url=lambda: "http://ha:8123", token=lambda: "TOKEN")
ha = speech.HaStt(types.SimpleNamespace(home=link))
check("HA: заголовок запису", ha.hear(wav(), "uk-UA", "stt.google_ai_stt", []) == "привіт" and sent["url"] == "http://ha:8123/api/stt/stt.google_ai_stt"
      and sent["headers"]["X-Speech-Content"] == "format=wav; codec=pcm; sample_rate=16000; bit_rate=16; channel=1; language=uk-UA")
g = speech.GeminiStt(None, "KEY"); r = g.hear(wav(), "uk-UA", "", ["Вітальня"]); b = json.loads(sent["body"])
check("Gemini: словник і мови", r == "привіт Mozok" and sent["headers"]["x-goog-api-key"] == "KEY" and b["store"] is False and b["input"][0]["mime_type"] == "audio/wav"
      and b["generation_config"]["transcription_config"] == {"language_codes": ["uk-UA", "en-US"], "custom_vocabulary": ["Вітальня"]})
o = speech.OpenAiStt(None, "KEY"); r = o.hear(wav(), "uk-UA", "", ["Вітальня", "зло<b>"]); body = sent["body"]
check("OpenAI: поля форми", r == "привіт" and b'name="model"\r\n\r\ngpt-transcribe' in body and body.count(b'name="languages[]"') == 2 and "Вітальня".encode() in body and b"<b>" not in body and body.rstrip().endswith(b"--"))
check("не під'єднаний HA", refuses(speech.HaStt(types.SimpleNamespace(home=types.SimpleNamespace(configured=lambda: False))).hear, wav(), "uk-UA", "x", [], has="не під'єднано"))

import shutil; shutil.rmtree(tmp, ignore_errors=True)
print(f"{ok} ok, {fail} fail"); raise SystemExit(bool(fail))

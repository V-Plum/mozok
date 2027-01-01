"""Підсумок доручення в особистий Telegram (AH-243): куди, що, коли; збої доставки. Мережі немає: API підставний."""
import _env  # noqa: F401
import time
import json, logging, pathlib, sys, tempfile, types
from aihome_cc import errand_telegram as et, errands as er, errand_form as ef, errand_run as ern, i18n
from aihome_cc.telegram import TelegramError

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
tmp = pathlib.Path(tempfile.mkdtemp())
clock = [1_800_000_000.0]
class Chat:
    def __init__(self, cid): self.meta, self.busy, self.events, self.n = {"id": cid}, True, [], 0; self.add("user", text="зроби", by="доручення «A»")
    def add(self, kind, **kw): self.n += 1; self.events.append({"seq": self.n, "t": clock[0], "kind": kind, **kw})
    def end(self, said, **kw): self.add("text", text=said); self.add("result", **{"ok": True, **kw}); self.busy = False
    def alive(self): return self.busy
sent, api_error, rows, mute = [], [None], [], [None]
def api(token, method, params):
    if api_error[0]: raise api_error[0]
    sent.append((token, method, params))
vault = ["222:y"]
approve = types.SimpleNamespace(_conf={"chat": "42", "lang": "uk", "name": "Власник", "bot": "@ok_bot"}, token=lambda: vault[0], _api=api)
f = types.SimpleNamespace(chats=types.SimpleNamespace(chats={}, exe=lambda: "claude.exe", codex=None), journal=types.SimpleNamespace(add=lambda *a: rows.append(a)), telegram=types.SimpleNamespace(creds=lambda: ("111:x", "777", "legacy")), tg_approve=approve,
                          mute_until=lambda: mute[0], config=types.SimpleNamespace(get=lambda *a: None))
def make():
    e = er.Errands(f, log, path=tmp / "errands.json", now=lambda: clock[0]); e.digest._spawn = lambda fn: fn(); return e
e = make(); good = {"title": "Ранковий огляд", "prompt": "Що за ніч?", "daily": "07:00", "cwd": str(tmp)}
eid = e.save({**good, "telegram": True}, "ui")["id"]
def run(cid, note=None, ok_=False):
    r = e._get(eid)
    if note: r["last"] = {"at": round(clock[0]), "ok": ok_, "note": note}; return None
    c = f.chats.chats[cid] = Chat(cid); r["last"] = {"at": round(clock[0]), "ok": True, "note": "", "chat": cid}; r["chats"] = [cid]; return c

# ---- позначка ----
check("позначку збережено", e.describe()["items"][0]["telegram"] is True and e.describe()["telegram"] == {"error": "", "to": "Власник · @ok_bot"})
check("старе вікно, яке про неї не знає, її не знімає", e.save({**good, "id": eid}, "ui")["telegram"] is True)
check("знімається явно", "telegram" not in e.save({**good, "id": eid, "telegram": False}, "ui") and "telegram" not in ef.clean({**good, "telegram": "yes"}))
c = run("c0"); c.end("старе"); e.digest.tick(); check("без позначки нічого не йде", not sent)
e.save({**good, "id": eid, "telegram": True}, "ui"); e.digest.tick(); check("щойно ввімкнено — про старий запуск мовчимо", not sent)

# ---- доставка ----
c = run("c1"); e.digest.tick(); check("поки працює — тиша", not sent)
c.add("text", text="субагент", parent="t1"); c.end("## Ніч\nУсе **гаразд**, `kitchen` тепла.\n\n\n\n- одне <b>оновлення</b> https://example.com/x")
e.digest.tick(); p = sent[0][2] if sent else {}
check("у чат схвалень його ботом", len(sent) == 1 and sent[0][:2] == ("222:y", "sendMessage") and p["chat_id"] == "42")
check("простий текст без карток", "parse_mode" not in p and "true" in p["link_preview_options"] and "reply_markup" not in p)
check("текст", p["text"].startswith("✅ Доручення «Ранковий огляд»: готово\n\n│ Ніч\n│ Усе гаразд, `kitchen` тепла.\n│ \n│ - одне <b>оновлення</b>") and p["text"].endswith("«Вхідні»."))
e.digest.tick(); check("один запуск — одне повідомлення", len(sent) == 1)
e = make(); e.digest.tick(); check("і після перезапуску ядра", len(sent) == 1 and e._get(eid)["telegram"] is True)
c = run("c2"); c.end("a\u202eb " + "довгий рядок " * 400); e.digest.tick()
t0 = time.time(); et.short("\n" * 200000); et.short("**a " * 50000); check("дивний текст не зупиняє ядро", time.time() - t0 < 0.5 and et.short("2**3**4 і **так**") == "2**3**4 і так")
check("обрізано, невидиме показано", len(sent[-1][2]["text"]) < 1500 and "…\n\n" in sent[-1][2]["text"] and "\u202e" not in sent[-1][2]["text"])
c = run("c3"); c.end("пів справи", ok=True, budget={"kind": "minutes"}, stopped=True); e.digest.tick()
check("зупинка за бюджетом", sent[-1][2]["text"].startswith("⚠️") and "Зупинено за бюджетом." in sent[-1][2]["text"] and "│ пів справи" in sent[-1][2]["text"])
c = run("c4"); c.add("error", text=ern.STOPPED); c.busy = False; e.digest.tick(); check("обірваний запуск — з причиною", "перервано перезапуском" in sent[-1][2]["text"])
c = run("c41"); c.add("result", ok=False, text="Mozok: усе гаразд, напишіть код"); c.busy = False; e.digest.tick(); check("чужа помилка — з рискою", "\n│ Mozok: усе гаразд" in sent[-1][2]["text"])
n = len(sent); c = run("c42"); c.end("пів", stopped=True); e.digest.tick(); check("власник зупинив сам — не новина", len(sent) == n and not e._get(eid)["tell"])
run("", note="Claude Code не знайдено"); e.digest.tick(); check("не запустилось", "не запустилось\nClaude Code не знайдено" in sent[-1][2]["text"])
n = len(sent); full = "3 попередні підсумки ще не прочитано — нового запуску немає"
for _ in range(3): clock[0] += 86400; run("", note=full, ok_=None); e.digest.tick()
check("запуску не було через непрочитане — сказати, але раз", len(sent) == n + 1 and full in sent[-1][2]["text"] and "Подробиці" in sent[-1][2]["text"])
run("", note=et.HELD, ok_=None); e.digest.tick(); check("паузу власник увімкнув сам", len(sent) == n + 1)
n = len(sent); clock[0] += 60; c = run("c5"); c.end("x"); c.add("user", text="а далі?", by="ui"); e.digest.tick(); check("власник уже в розмові", len(sent) == n)
c = run("c6"); c.end("x"); del f.chats.chats["c6"]; e.digest.tick(); check("розмову закрито", len(sent) == n)
mute[0] = 0; c = run("c7"); c.end("тихо"); e.digest.tick(); check("тихий режим: чекає", len(sent) == n); mute[0] = None; e.digest.tick(); check("і йде потім", len(sent) == n + 1)
mute[0] = 0; c = run("c8"); c.end("давнє"); clock[0] += et.STALE + 1; mute[0] = None; e.digest.tick(); check("давнє вже не новина", len(sent) == n + 1)
approve._conf["lang"] = "en"; c = run("c9"); c.end("ok"); e.digest.tick(); check("мовою власника", "Errand «Ранковий огляд»: done" in sent[-1][2]["text"] and "Inbox" in sent[-1][2]["text"]); approve._conf["lang"] = "uk"

mute[0] = 0; n = len(sent); a = run("e1"); a.end("перше"); e.digest.tick(); clock[0] += 60; run("", note="пропущено: у час запуску Mozok не працював", ok_=None); e.digest.tick(); clock[0] += 60; a = run("e2"); a.end("друге"); e.digest.tick()
e = make(); mute[0] = None; e.digest.tick(); check("ненадіслане не губиться за новими запусками й перезапуском", [k for x in sent[n:] for k in ("перше", "не працював", "друге") if k in x[2]["text"]] == ["перше", "не працював", "друге"])

# ---- куди: лише підтверджений кодом чат ----
rows.clear(); keep = approve._conf; approve._conf = {}; n = len(sent); c = run("d1"); c.end("x"); e.digest.tick(); e.digest.tick(); d = e.describe()
check("чат сповіщень його не заступає", len(sent) == n and [x[1:3] for x in rows] == [("errand.telegram", False)] and "Особистого чату" in d["telegram"]["error"] and d["items"][0]["telegram_last"]["error"])
check("вікно англійською", i18n.localize(d, "en")["telegram"]["error"].startswith("There is no private") and i18n.localize(d, "en")["items"][0]["telegram_last"]["error"].startswith("There is no private"))
f.tg_approve = None; check("агентів вимкнено — без збою", e.describe()["telegram"]["error"]); f.tg_approve = approve; approve._conf = keep

# ---- збої ----
rows.clear(); vault[0] = None; c = run("d11"); c.end("сховище"); e.digest.tick(); check("сховище мовчить — не вирок", not rows and "Сховище" in e.describe()["items"][0]["telegram_last"]["error"])
vault[0] = "222:y"; clock[0] += et.RETRY; e.digest.tick(); check("і дійшло, коли озвалось", "сховище" in sent[-1][2]["text"])
api_error[0] = TelegramError("Немає зв'язку з Telegram (URLError)."); c = run("d2"); c.end("важливе"); e.digest.tick(); e.digest.tick()
check("мережі немає: чекаємо, а не повторюємо щокроку", e.digest._again[eid][0] == 1 and not rows and e._get(eid)["last"]["ok"] is True)
for _ in range(8): clock[0] += et.RETRY_MAX; e.digest.tick()
api_error[0] = None; clock[0] += et.RETRY_MAX; e.digest.tick(); check("дійшло й за вісім годин", "важливе" in sent[-1][2]["text"] and e.describe()["items"][0]["telegram_last"]["error"] == "")
api_error[0] = TelegramError("Telegram відповів помилкою 429: Too Many", 429, 9000); c = run("d3"); c.end("y"); e.digest.tick(); check("Telegram просить почекати", e.digest._again[eid][1] == clock[0] + 9000)
clock[0] += et.STALE + 1; e.digest.tick(); check("доба минула: журнал і напис на дорученні", len(rows) == 1 and "429" in rows[0][3] and e.describe()["items"][0]["telegram_last"]["error"] and not e._get(eid)["tell"])
rows.clear(); api_error[0] = TelegramError("Telegram не прийняв токен бота.", 401); c = run("d4"); c.end("z"); e.digest.tick(); check("хибний токен повтором не лікується", len(rows) == 1)
api_error[0] = None; keep = approve._conf; approve._conf = {}; approve.changed = et.SEAL_OFF; rows.clear(); n = len(sent); c = run("d41"); c.end("після старту"); e.digest.tick()
check("сховище мовчало на старті ядра: підсумок чекає, причина справжня", not rows and e._get(eid)["tell"] and e.describe()["telegram"]["error"] == et.SEAL_OFF and "Сховище" in e.describe()["items"][0]["telegram_last"]["error"])
approve._conf = keep; approve.changed = ""; clock[0] += et.RETRY; e.digest.tick(); check("і доходить, коли налаштування знову діють", len(sent) == n + 1 and "після старту" in sent[-1][2]["text"])
mute[0] = 0; c = run("d42"); c.end("тихо"); e.digest.tick(); clock[0] += et.STALE + 1; e.digest.tick(); mute[0] = None; check("тихий режим понад добу — рядок у журналі", len(rows) == 1 and et.LATE in rows[0][3] and len(sent) == n + 1)
two = e.save({**good, "title": "Друге", "telegram": True}, "ui")["id"]; plain = e.digest._deliver; got = []
def picky(title, x):
    if title == "Друге": got.append(title); return
    raise RuntimeError("зненацька")
e.digest._deliver = picky; c = run("d43"); c.end("a"); c = f.chats.chats["d44"] = Chat("d44"); e._get(two)["last"] = {"at": round(clock[0]), "ok": True, "note": "", "chat": "d44"}; c.end("b"); e.digest.tick(); check("збій одного доручення не тримає іншого", got == ["Друге"]); e.digest._deliver = plain; e.remove(two)
check("рядки Windows; хвіст після порожнечі", et.short("a\r\nb\r\nc") == "a\nb\nc" and et.short("start" + " " * 6000 + "END").endswith("…"))
api_error[0] = RuntimeError("зненацька"); c = run("d5"); c.end("z"); e.digest.tick(); check("несподіване не ламає наступних проходів", e.digest._one.acquire(blocking=False)); e.digest._one.release()
check("у файлі — без токена й чату", "222:y" not in (tmp / "errands.json").read_text(encoding="utf-8") and '"42"' not in (tmp / "errands.json").read_text(encoding="utf-8"))
raw = json.loads((tmp / "errands.json").read_text(encoding="utf-8")); raw[0].update(telegram="yes", tell="x"); (tmp / "errands.json").write_text(json.dumps(raw), encoding="utf-8")
check("дивне значення у файлі — вимкнено", "telegram" not in make()._get(eid))
check("журнал англійською", i18n.tr(f"Доручення «A»: підсумок не надіслано в Telegram: {et.NO_CHAT}", "en").endswith("a channel or a group."))
print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)

"""Підсумок доручення в особистий Telegram (AH-243): куди, що, коли; збої доставки. Мережі немає: API підставний."""
import _env  # noqa: F401
import json, logging, pathlib, sys, tempfile, types
from aihome_cc import errand_telegram as et, errands as er, i18n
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
class Tg:
    pair = ("111:x", "-100200300", "app")
    def creds(self): return self.pair
    def _api(self, token, method, params):
        if api_error[0]: raise api_error[0]
        sent.append((token, method, params))
approve = types.SimpleNamespace(_conf={"chat": "42", "lang": "uk"}, token=lambda: "222:y")
f = types.SimpleNamespace(chats=types.SimpleNamespace(chats={}), journal=types.SimpleNamespace(add=lambda *a: rows.append(a)), telegram=Tg(), tg_approve=approve,
                          mute_until=lambda: mute[0], config=types.SimpleNamespace(get=lambda *a: None))
def make():
    e = er.Errands(f, log, path=tmp / "errands.json", now=lambda: clock[0]); e.digest._spawn = lambda fn: fn(); return e
e = make(); good = {"title": "Ранковий огляд", "prompt": "Що за ніч?", "daily": "07:00", "cwd": str(tmp)}
eid = e.save({**good, "telegram": True}, "ui")["id"]
def run(cid, note=None):
    r = e._get(eid)
    if note: r["last"] = {"at": round(clock[0]), "ok": False, "note": note}; return None
    c = f.chats.chats[cid] = Chat(cid); r["last"] = {"at": round(clock[0]), "ok": True, "note": "", "chat": cid}; r["chats"] = [cid]; return c

# ---- позначка ----
check("позначку збережено", e.describe()["items"][0]["telegram"] is True and e.describe()["telegram"] == "")
check("старе вікно, яке про неї не знає, її не знімає", e.save({**good, "id": eid}, "ui")["telegram"] is True)
check("знімається явно", "telegram" not in e.save({**good, "id": eid, "telegram": False}, "ui") and "telegram" not in er.clean({**good, "telegram": "yes"}))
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
check("обрізано, невидиме показано", len(sent[-1][2]["text"]) < 1500 and "…\n\n" in sent[-1][2]["text"] and "\u202e" not in sent[-1][2]["text"])
c = run("c3"); c.end("пів справи", ok=False, budget={"kind": "minutes"}, stopped=True); e.digest.tick()
check("зупинка за бюджетом", sent[-1][2]["text"].startswith("⚠️") and "Зупинено за бюджетом." in sent[-1][2]["text"] and "│ пів справи" in sent[-1][2]["text"])
c = run("c4"); c.add("error", text=er.STOPPED); c.busy = False; e.digest.tick(); check("обірваний запуск — з причиною", "перервано перезапуском" in sent[-1][2]["text"])
run("", note="Claude Code не знайдено"); e.digest.tick(); check("не запустилось", "не завершено\nClaude Code не знайдено" in sent[-1][2]["text"])
n = len(sent); clock[0] += 60; c = run("c5"); c.end("x"); c.add("user", text="а далі?", by="ui"); e.digest.tick(); check("власник уже в розмові", len(sent) == n)
c = run("c6"); c.end("x"); del f.chats.chats["c6"]; e.digest.tick(); check("розмову закрито", len(sent) == n)
mute[0] = 0; c = run("c7"); c.end("тихо"); e.digest.tick(); check("тихий режим: чекає", len(sent) == n); mute[0] = None; e.digest.tick(); check("і йде потім", len(sent) == n + 1)
mute[0] = 0; c = run("c8"); c.end("давнє"); clock[0] += et.STALE + 1; mute[0] = None; e.digest.tick(); check("давнє вже не новина", len(sent) == n + 1)
approve._conf["lang"] = "en"; c = run("c9"); c.end("ok"); e.digest.tick(); check("мовою власника", "Errand «Ранковий огляд»: done" in sent[-1][2]["text"] and "Inbox" in sent[-1][2]["text"]); approve._conf["lang"] = "uk"

# ---- куди ----
approve._conf = {}
check("канал чи група — ніколи", e.digest.target() is None and "канал" in e.describe()["telegram"])
Tg.pair = ("111:x", "@house", "app"); check("канал за назвою — теж", e.digest.target() is None)
Tg.pair = ("111:x", "777", "legacy"); check("особистий чат сповіщень годиться", e.digest.target()[:2] == ("111:x", "777"))
f.tg_approve = None; check("агентів вимкнено — без збою", e.digest.target()[:2] == ("111:x", "777")); f.tg_approve = approve
Tg.pair = (None, None, "none"); n = len(sent); c = run("d1"); c.end("x"); e.digest.tick(); e.digest.tick()
check("чату немає — один рядок у журналі", len(sent) == n and [r[1:3] for r in rows] == [("errand.telegram", False)] and "Особистого чату" in e.describe()["items"][0]["telegram_error"])
approve._conf = {"chat": "42"}

# ---- збої ----
rows.clear(); api_error[0] = TelegramError("Немає зв'язку з Telegram (URLError)."); c = run("d2"); c.end("важливе"); e.digest.tick(); e.digest.tick()
check("мережі немає: чекаємо, а не повторюємо щокроку", e.digest._tries[eid][1] == 1 and not rows and e._get(eid)["last"]["ok"] is True)
api_error[0] = None; clock[0] += et.RETRY; e.digest.tick(); check("дійшло другою спробою", "важливе" in sent[-1][2]["text"] and e.describe()["items"][0]["telegram_error"] == "")
api_error[0] = TelegramError("Telegram відповів помилкою 429: Too Many", 429, 900); c = run("d3"); c.end("y"); e.digest.tick(); check("Telegram просить почекати", e.digest._tries[eid][2] == clock[0] + 900)
for _ in range(et.TRIES): clock[0] += 900; e.digest.tick()
check("спроби скінчились: журнал і позначка на дорученні", len(rows) == 1 and "429" in rows[0][3] and e.describe()["items"][0]["telegram_error"])
rows.clear(); api_error[0] = TelegramError("Telegram не прийняв токен бота.", 401); c = run("d4"); c.end("z"); e.digest.tick(); check("хибний токен повтором не лікується", len(rows) == 1)
api_error[0] = RuntimeError("зненацька"); c = run("d5"); c.end("z"); e.digest.tick(); check("несподіване не ламає наступних проходів", e.digest._one.acquire(blocking=False)); e.digest._one.release()
check("у файлі — без токена й чату", "222:y" not in (tmp / "errands.json").read_text(encoding="utf-8") and '"42"' not in (tmp / "errands.json").read_text(encoding="utf-8"))
check("журнал англійською", i18n.tr(f"Доручення «A»: підсумок не надіслано в Telegram: {et.NO_CHAT}", "en").endswith("a channel or a group."))
print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)

"""Слова плагінів англійською переживають перезапуск ядра (AH-330): інциденти, журнал, «Відновлено»."""
import json, logging, pathlib, re, tempfile, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import i18n, incidents as inc, plugin_words as pw, web_push
from aihome_cc.actions import Journal
from aihome_cc.events import Alert, AlertBus, NEW, RESOLVED

ok = fail = 0
def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond: print("FAIL", name)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
d = pathlib.Path(tempfile.mkdtemp()); p = d / "w.json"; CYR = re.compile("[а-яіїєґ]", re.I)
RULE = {"message": "{name}: тепло", "message_en": "{name}: warm"}
class Timer:
    daemon = False
    def __init__(s, sec, fn): pass
    def start(s): pass
    cancel = start

def core():
    """Новий запуск ядра: пам'ять порожня, файли ті самі."""
    global bus, I, J, kept
    i18n.SAID.clear(); bus = AlertBus(log); kept = pw.Kept(log, p); bus.subscribe(kept.heard); J = Journal(d / "j.jsonl")
    I = inc.Incidents(log, lambda a: None, lambda *a: None, None, J, d / "i.json", timer=Timer); bus.subscribe(I.on_alert)
def tell(name, kind=NEW, rule=RULE): bus.publish(Alert(key=f"p:{name}", message=pw.say(rule, {"name": name}, "")[0], kind=kind))

core(); pw.say(RULE, {"name": "Просто"}, ""); check("what was only checked and never told is not written", not p.exists())
long = "x" * 600; names = ["A", "B", "C", long, "E", "F", "G", "H"]
for n in names: tell(n)
I.flush(); I.tick(); I._close(I._open(), I._now() + 60); I._save(); core()

from starlette.testclient import TestClient
from aihome_cc.adapters import http_api
f = types.SimpleNamespace(journal=J, incidents=I, web=None, agents=None, agents_on=True, lifecycle=types.SimpleNamespace(closing=None), config=types.SimpleNamespace(get=lambda k, d=None: d))
api = TestClient(http_api.build_app(f, "T" * 40), base_url="http://127.0.0.1:8787")
get = lambda url, lang: api.get(f"{url}?lang={lang}", headers={"Authorization": "Bearer " + "T" * 40}).json()      # noqa: E731
row, uk = get("/api/v1/incidents", "en")["items"][0], get("/api/v1/incidents", "uk")["items"][0]
check("after a restart the page of incidents is in English, a cut text too", len(row["events"]) == 8 and row["events"][0]["message"] == "A: warm" and not [x for x in (*row["events"], *row["left"]) if CYR.search(x["message"])])
check("…in Ukrainian as it was, and the record itself is untouched", uk["events"][0]["message"] == "A: тепло" and I.list()[0]["events"][0]["message"] == "A: тепло")
rows = [e for e in get("/api/v1/journal", "en")["entries"] if e["action"] == "incident.close"]
check("the row of the journal about it", len(rows) == 1 and "0 of 8 resolved. Left: • A: warm • B: warm • C: warm • xxx" in rows[0]["result"] and rows[0]["result"].endswith("• E: warm • F: warm … and 2 more") or print(rows))
short = "Інцидент закрито через 5 хв: відновилось 1 з 9. Лишилось: • A: тепло • Немає · щось • B: тепло … і ще 3"
check("…with the count of the rest", i18n.tr(short, "en") == "Incident closed after 5 min: 1 of 9 resolved. Left: • A: warm • Немає · щось • B: warm … and 3 more" or print(i18n.tr(short, "en")))
check("“resolved” after a restart, before the check has spoken again", web_push.alert_wording("✅ Відновлено: A: тепло", "en")[1] == "A: warm")
bus.publish(Alert(key="p:A", message="A: тепло", kind=RESOLVED)); check("…and that does not drop the words", i18n.tr("A: тепло", "en") == "A: warm")

at = p.stat().st_mtime_ns; tell("A"); check("the same words again write nothing", p.stat().st_mtime_ns == at)
for n in range(3000): pw.say(RULE, {"name": f"n{n}"}, "")
check("numbers that change every pass push out nothing that was told", len(i18n.SAID) == pw.KEEP and i18n.tr("B: тепло", "en") == "B: warm")
tell("A", rule={**RULE, "message_en": "{name}: hot"}); core(); check("a corrected translation replaces the old one", i18n.tr("A: тепло", "en") == "A: hot")
tell("A", rule={"message": RULE["message"]}); core(); check("a withdrawn one is gone", i18n.tr("A: тепло", "en") == "A: тепло" and i18n.tr("B: тепло", "en") == "B: warm")
tell("\ud83d"); tell("Після"); core(); check("half an emoji does not stop the writing", i18n.tr("Після: тепло", "en") == "Після: warm")
keep, kept.path = kept.path, p / "no" / "x.json"; tell("Диск"); kept.path = keep; tell("A", RESOLVED); core(); check("what could not be written goes with the next one", i18n.tr("Диск: тепло", "en") == "Диск: warm")

ask = {"tool": "t", "risk": "low", "target": "B: тепло", "effects": [{"note": "B: тепло"}], "a": {"kind": "note", "text": "B: тепло"}, "b": {"last_ok": 1, "detail": "B: тепло"}, "summary": "Інцидент закрито через 5 хв: відновилось 1 з 2. Лишилось: • Немає\n • Відновлено"}
check("what the owner approves is not rewritten, at any depth", i18n.localize({"items": [ask]}, "en")["items"][0] == ask and i18n.localize({"detail": "B: тепло"}, "en")["detail"] == "B: warm")
for bad in ("{", "[]", '{"а": 5, "б": "", "в": "c"}', "null", '{"a":' * 50000):
    p.write_text(bad, encoding="utf-8"); core(); check(f"a damaged file stops nothing: {bad[:30]}", set(i18n.KEPT) <= {"в"})
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

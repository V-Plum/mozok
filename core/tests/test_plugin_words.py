"""Слова плагінів англійською переживають перезапуск ядра (AH-330): журнал, інциденти, «знову гаразд»."""
import json, logging, pathlib, tempfile
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import i18n, plugin_words as pw

ok = fail = 0
def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond: print("FAIL", name)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
p = pathlib.Path(tempfile.mkdtemp()) / "w.json"
RULE = {"message": "{name}: тепло", "message_en": "{name}: warm"}
en = lambda s: i18n.localize({"result": s}, "en")["result"]      # noqa: E731
def restart(): pw.flush(); i18n.SAID.clear(); pw.load(log, p)

pw.say(RULE, {"name": "А"}, ""); pw.flush(); check("before the core has loaded them nothing is written", not p.exists() and pw._timer is None)
i18n.SAID.clear(); pw.load(log, p); pw.say(RULE, {"name": "Кухня"}, "")
check("written together, not at once", not p.exists() and pw._timer is not None and pw._timer.daemon)
restart(); check("an old row of the journal is in English after a restart", en("Кухня: тепло") == "Кухня: warm" and en("Спальня: тепло") == "Спальня: тепло")
check("what the owner approves is still not rewritten", i18n.localize({"tool": "t", "risk": "low", "target": "Кухня: тепло"}, "en")["target"] == "Кухня: тепло")
at = p.stat().st_mtime_ns; pw.say(RULE, {"name": "Кухня"}, ""); check("the same warning again writes nothing", pw._timer is None and p.stat().st_mtime_ns == at)
pw.remember("Кухня: тепло", "Кухня: hot"); restart(); check("a corrected translation replaces the old one", en("Кухня: тепло") == "Кухня: hot")
keep, pw.KEEP = pw.KEEP, 3
for n in range(5): pw.remember(f"х{n}", f"x{n}")
restart(); check("the oldest fall out", list(json.loads(p.read_text(encoding="utf-8"))) == ["х2", "х3", "х4"] and len(i18n.SAID) == 3); pw.KEEP = keep
for bad in ("{", "[]", '{"а": 5, "б": "", "в": "c"}', "null"):
    i18n.SAID.clear(); p.write_text(bad, encoding="utf-8"); pw.load(log, p); check(f"a damaged file stops nothing: {bad}", set(i18n.SAID) <= {"в"})
pw.remember("г", "g"); pw._path = p.parent / "w.json" / "no" / "x.json"; pw.flush(); check("a file that cannot be written is not a crash", i18n.tr("г", "en") == "g")
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

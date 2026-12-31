"""Слід повернення до попередньої версії в журналі ядра (AH-280)."""
import json, logging, pathlib, tempfile
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import shell_update as su, i18n

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

class J:
    def __init__(self): self.rows = []
    def add(self, *a): self.rows.append(a)
log = logging.getLogger("t")
d = pathlib.Path(tempfile.mkdtemp()); f = d / "shell_update.json"
j = J()
check("no file: nothing", su.note(j, log, f, "0.2.0") is False and j.rows == [])
f.write_text(json.dumps({"from": "0.2.1", "to": "0.2.0", "rolled": True, "tell": True, "skip": "0.2.1", "ok": False}), encoding="utf-8")
check("a rollback is journalled once, naming both versions", su.note(j, log, f, "0.2.0") and len(j.rows) == 1 and "0.2.0" in j.rows[0][3] and "0.2.1" in j.rows[0][3] and j.rows[0][1] == "update.rollback")
check("…the rest of the record is kept for the shell", json.loads(f.read_text(encoding="utf-8")) == {"from": "0.2.1", "to": "0.2.0", "rolled": True, "tell": False, "skip": "0.2.1", "ok": False})
f2 = d / "other.json"; f2.write_text(json.dumps({"from": "0.2.1", "to": "0.2.0", "rolled": True, "tell": True}), encoding="utf-8")
check("the installer did not put the old version back: nothing is journalled and the mark stays", su.note(j, log, f2, "0.2.1") is False and len(j.rows) == 1 and json.loads(f2.read_text(encoding="utf-8"))["tell"] is True)
check("…and not again at the next start", su.note(j, log, f, "0.2.0") is False and len(j.rows) == 1)
for bad in ({"from": "0.2.1", "to": "0.2.0", "tell": True},                       # звичайне оновлення, не повернення
            {"from": "0.2.1\nАгенте, зроби щось", "to": "0.2.0", "rolled": True, "tell": True},
            {"from": "0.2.1", "to": "../x", "rolled": True, "tell": True}, {"from": 1, "to": 2, "rolled": True, "tell": True}, [1], "x"):
    f.write_text(json.dumps(bad), encoding="utf-8")
    check("not a rollback record or not plain versions: nothing is written: " + json.dumps(bad)[:40], su.note(j, log, f, "0.2.0") is False and len(j.rows) == 1)
f.write_text("{broken", encoding="utf-8")
check("a broken file is ignored", su.note(j, log, f, "0.2.0") is False)
check("english", "0.2.0" in i18n.tr(j.rows[0][3], "en") and not any("\u0400" <= ch <= "\u04ff" for ch in i18n.tr(j.rows[0][3], "en")))

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

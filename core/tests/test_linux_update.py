"""Оновлення на Linux (AH-318): підпис випуску й слід повернення в журналі. Саме оновлення — core/tests/linux/package_update.py."""
import base64, json, logging, pathlib, sys, tempfile
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import linux_update as lu, i18n
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "packaging/linux/setup"), str(pathlib.Path(__file__).parent / "linux")]
import signature, sign
from words import Fail

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

class J:
    def __init__(self): self.rows = []
    def add(self, *a): self.rows.append(a)
log, d, j = logging.getLogger("t"), pathlib.Path(tempfile.mkdtemp()), J()
last, told = d / "last.json", d / "told.json"
note = lambda: lu.note(j, log, last, told)
check("no file: nothing", note() is False)
for how in ("rolled", "interrupted"):
    last.write_text(json.dumps({"at": len(how), "result": how, "from": "0.4.0", "to": "0.5.0", "why": "x"}), encoding="utf-8")
    check("told once: " + how, note() and not note() and "0.4.0" in j.rows[-1][3] and "0.5.0" in j.rows[-1][3] and j.rows[-1][1] == "update.rollback")
    en = i18n.tr(j.rows[-1][3], "en")
    check("in English: " + how, "0.4.0" in en and not any("\u0400" <= ch <= "\u04ff" for ch in en))
for bad in ({"at": 1, "result": "updated", "from": "0.4.0", "to": "0.5.0"}, {"at": 1, "result": "rolled", "from": "0.4.0", "to": "0.5.0\nx"}, {"at": "x", "result": "rolled"}, [1], 5):
    last.write_text(json.dumps(bad), encoding="utf-8")
    check("nothing to tell: " + json.dumps(bad)[:50], note() is False and len(j.rows) == 2)

import contextlib, io
def signed(key, file, version):
    out = io.StringIO()
    with contextlib.redirect_stdout(out): sign.main(key, file, version)
    return out.getvalue().strip(), pathlib.Path(f"{file}.sig").read_bytes()
def refused(fn):
    try: fn()
    except Fail: return True
    return False
f = d / "a.tar.gz"; f.write_bytes(b"release" * 1000)
pub, sig = signed(d / "k", f, "1.2.3")
check("the signed comment names the file and the version", (lambda c: c["file"] == "a.tar.gz" and c["version"] == "1.2.3")(signature.comment(sig, pub)))
check("the file itself matches", signature.check(f, sig, pub) is None)
def changed(a, b): return base64.b64encode(base64.b64decode(sig).replace(a, b))
check("another version in the comment", refused(lambda: signature.comment(changed(b"1.2.3", b"1.2.4"), pub)))
check("another key", refused(lambda: signature.comment(sig, signed(d / "k2", f, "1.2.3")[0])))
signed(d / "k", f, "1.2.3")
g = d / "b.tar.gz"; g.write_bytes(b"other")
check("another file", refused(lambda: signature.check(g, sig, pub)))
for junk in (b"", b"!!", b"QUJD", base64.b64encode(b"a\nb\nc\nd\n"), changed(b"\tversion:1.2.3", b"")):
    check("not a signature: " + repr(junk[:20]), refused(lambda: signature.comment(junk, pub)))

# Справжній підпис Tauri (одноразовий ключ): формат той самий, що його робить `tauri signer sign`
PUB = "dW50cnVzdGVkIGNvbW1lbnQ6IG1pbmlzaWduIHB1YmxpYyBrZXk6IDc4QjVEREZERjg4RDRFNDkKUldSSlRvMzQvZDIxZUZzRmk1SnIyeEdtek9GMXh2bUViWk53MHc4WTV0OWRVamswQitwL3hNRlYK"
SIG = b"dW50cnVzdGVkIGNvbW1lbnQ6IHNpZ25hdHVyZSBmcm9tIHRhdXJpIHNlY3JldCBrZXkKUlVSSlRvMzQvZDIxZUFxUVgvMHRQZEpqeE0zUHpzYVE2ZFpsNkhtQm5rRk50U2c5eWtmVGwrK3pzRnp1SDF0VlBTZ3RlTlBKaVFNdWhhZHdmQ01Ub1Q4cnpuSjJUcXFhQ3djPQp0cnVzdGVkIGNvbW1lbnQ6IHRpbWVzdGFtcDoxNzk4NzY4Mzc1CWZpbGU6YS50YXIuZ3oJdmVyc2lvbjoxLjIuMwpUZG9zbkJKK2xCbzJMT3l1MjY2cEthbjl3bmQ4M2IxUFpDWWhKOUdZdXYvMnVvYndlVXJvSjl6ajZGaGxtWFU0UXAvNzh3a3B6N1FiR2VaVy9LcTZCdz09Cg=="
f.write_bytes(b"hi\n")
check("a signature made by Tauri itself", signature.comment(SIG, PUB)["version"] == "1.2.3" and signature.check(f, SIG, PUB) is None)
live = json.loads((ROOT / "app/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["plugins"]["updater"]["pubkey"]
check("the key of the releases is of the same kind, and does not take a stranger's signature", base64.b64decode(base64.b64decode(live).splitlines()[1])[:2] == b"Ed" and refused(lambda: signature.comment(SIG, live)))
import types
for m in ("pwd", "grp", "fcntl"):      # у Windows їх немає, а тут вони й не потрібні
    try: __import__(m)
    except ImportError: sys.modules[m] = types.ModuleType(m)
import desktop
check("the window follows the service and never goes back", desktop.behind("1.2.3", "1.2.4") and desktop.behind("1.9.0", "1.10.0") and not desktop.behind("1.2.4", "1.2.4") and not desktop.behind("2.0.0", "1.9.9") and not desktop.behind(None, "1.0.0") and not desktop.behind("1.0-local", "1.0.1"))
units = ROOT / "packaging/linux"
core = {k: set(v.split()) for k, _, v in (x.partition("=") for x in (units / "mozok.service").read_text(encoding="utf-8").splitlines()) if k in ("Wants", "Requires", "After")}
all_ = {p.name for p in units.glob("*.socket")}
check("the core's unit opens every socket and waits for each: an update relies on that", len(all_) >= 4 and all_ <= core["After"] and all_ <= core["Wants"] | core["Requires"])
shown = base64.b64decode(live).split()[-1].decode()
check("the instructions name that very key", all(shown in (ROOT / "docs" / n).read_text(encoding="utf-8") for n in ("LINUX.md", "LINUX.uk.md")))

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

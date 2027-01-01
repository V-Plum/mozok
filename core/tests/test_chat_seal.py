"""Печатка на дозволах розмов (AH-326): дописане у файл повз Mozok не діє."""
import json
import logging
import pathlib
import sys
import tempfile
import threading
import time

import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import chats as ch, i18n, seal as sl
from aihome_cc.chat_seal import CHANGED

ok = fail = 0


def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond:
        print("FAIL", name)


class Ring:
    def __init__(self):
        self.d, self.down, self.reads = {}, False, 0

    def get_password(self, s, u):
        self.reads += 1
        if self.down:
            raise RuntimeError("no keyring")
        return self.d.get((s, u))

    def set_password(self, s, u, v):
        if self.down:
            raise RuntimeError("no keyring")
        self.d[(s, u)] = v


log = logging.getLogger("t")
log.addHandler(logging.NullHandler()); log.propagate = False
tmp = pathlib.Path(tempfile.mkdtemp())
ring = Ring()
FILE = tmp / "agent_chats.json"


def start(sealed=True):
    return ch.ChatRegistry(log, state=tmp, exe=lambda: "claude.exe", spawn=lambda *a, **k: None, reaper=False, ask_wait=8,
                           seal=sl.Seal(log, lambda: ring, "T", home="h") if sealed else None)


def edit(**fields):
    rows = json.loads(FILE.read_text(encoding="utf-8"))
    rows[0].update(fields)
    FILE.write_text(json.dumps(rows), encoding="utf-8")


def asks(c, tool, data):
    """Чи питає агент власника про цей виклик."""
    th = threading.Thread(target=lambda: c.ask(tool, data, "t"), daemon=True)
    th.start()
    end = time.time() + 5
    while th.is_alive() and not c.pending and time.time() < end:
        time.sleep(0.01)
    if not c.pending:
        return False
    c.answer(next(iter(c.pending)), False, "", "ui")
    th.join(3)
    return True


def grant(c, tool, data, **how):
    th = threading.Thread(target=lambda: c.ask(tool, data, "t"), daemon=True)
    th.start()
    end = time.time() + 5
    while not c.pending and time.time() < end:
        time.sleep(0.01)
    c.answer(next(iter(c.pending)), True, "", "ui", **how)
    th.join(3)


LS, RM = {"command": "ls"}, {"command": "rm -rf x"}
old = start(sealed=False)
cid = old.create(cwd=str(tmp)).meta["id"]
grant(old.get(cid), "Bash", LS, always=True)

reg = start()
check("a file from a version without the seal is accepted once", reg.get(cid).meta["allow"] == ["Bash: ls"] and [n[:2] for n in reg.perms.notes] == [("chat.allow.seal", True)] and start().perms.notes == [])
edit(allow=["Bash: ls", "Bash: rm -rf x"])
reg = start()
c = reg.get(cid)
check("a rule written into the file by hand: none is in force", c.meta["allow"] == [] and asks(c, "Bash", RM) and asks(c, "Bash", LS))
check("…and the journal is told", reg.perms.notes == [("chat.allow.unsigned", False, CHANGED)] and i18n.tr(CHANGED, "en") != CHANGED)
check("said once, not on every start", start().perms.notes == [])

c = reg.get(cid)
grant(c, "Bash", LS, always=True)
grant(c, "Edit", {"file_path": "a"}, minutes=60)
again = start()
check("what the owner allows survives a restart", again.get(cid).meta["allow"] == ["Bash: ls"] and list(again.get(cid)._temp()) == ["Edit"] and again.perms.notes == [])
good, vault = FILE.read_text(encoding="utf-8"), dict(ring.d)
def back():
    """Файл і сховище знову такі, як їх лишив Mozok: інакше наступна підміна звірялась би вже з іншим відбитком."""
    FILE.write_text(good, encoding="utf-8"); ring.d = dict(vault)      # noqa: E702
until = json.loads(good)[0]["allow_until"]
for name, fields in (("a longer time", {"allow_until": {"Edit": until["Edit"] + 5}}), ("another tool for an hour", {"allow_until": {**until, "Bash": until["Edit"]}}),
                     ("another folder", {"cwd": "C:/"}), ("a mode that does not ask", {"mode": "acceptEdits"}), ("odd values", {"allow": "Bash", "allow_until": [1]})):
    back()
    edit(**fields)
    r = start()
    m = r.get(cid).meta
    check(f"changed by hand, {name}: nothing is allowed", m["allow"] == [] and not r.get(cid)._temp() and m["mode"] == "manual" and len(r.perms.notes) == 1)
back()
edit(title="Інша назва", last=5)
check("a title is not a permission", start().get(cid).meta["allow"] == ["Bash: ls"])

back()
reg = start()
reg.get(cid).forget("Bash: ls")
FILE.write_text(good, encoding="utf-8")
check("an old copy of the file does not bring a removed rule back", start().get(cid).meta["allow"] == [])

# Режим без запитань, вибраний власником, переживає перезапуск і без жодного правила
reg = start(); reg.save()
reg.set_options(cid, mode="acceptEdits")
check("a mode the owner chose stays", start().get(cid).meta["mode"] == "acceptEdits")
edit(mode="auto")
check("a mode changed by hand goes back to asking", start().get(cid).meta["mode"] == "manual")

# Сховище паролів мовчить
reg = start(); reg.save(); c = reg.get(cid)
grant(c, "Bash", LS, always=True)
ring.down = True
reads = ring.reads
c.emit("note", text="x"); reg.save()
check("a save that changes no permission does not touch the password store", ring.reads == reads)
grant(c, "Bash", RM, always=True)
check("store silent: the work goes on, the rule is in force now", not asks(c, "Bash", RM) and "rm -rf" in FILE.read_text(encoding="utf-8"))
ring.down = False
check("…and after a restart nothing unconfirmed is in force", start().get(cid).meta["allow"] == [])
reg.save()
check("the next save with the store back confirms it", start().get(cid).meta["allow"] == ["Bash: ls", "Bash: rm -rf x"])

edit(allow=["Bash: ls", "Bash: rm -rf x", "WebFetch"])
ring.down = True
reg = start(); c = reg.get(cid); told = []
reg.perms.tell = lambda *a: told.append(a)
check("store silent at start: read as before", len(c.meta["allow"]) == 3)
c.emit("note", text="x"); reg.save()
ring.down = False
check("it answers: checked before a rule is used", asks(c, "WebFetch", {"url": "x"}) and c.meta["allow"] == [] and [t[0] for t in told] == ["chat.allow.unsigned"])
reg.save()
ring.down = True; reg = start(); ring.down = False
grant(reg.get(cid), "Bash", LS, always=True)
check("silent at start, then a new rule: confirmed as usual", start().get(cid).meta["allow"] == ["Bash: ls"])
check("without a seal nothing changes", start(sealed=False).get(cid).meta["allow"] == ["Bash: ls"])


# Роль: своя на кожну розмову
from aihome_cc.chat_base import ChatError      # noqa: E402
def runs(c):
    try: c._known_role(); return True      # noqa: E701
    except ChatError: return False
def rows(): return json.loads(FILE.read_text(encoding="utf-8"))      # noqa: E704
def put(r): FILE.write_text(json.dumps(r), encoding="utf-8")      # noqa: E704
reg = start(); w = reg.create(cwd=str(tmp), role="watcher", title="Вахта").meta["id"]; good, vault = rows(), dict(ring.d)
check("a role survives a restart; the other conversation has none", start().get(w).meta["role"] == "watcher" and runs(start().get(w)) and runs(start().get(cid)) and start().perms.notes == [])
def spoil(f):
    ring.d = dict(vault); r = json.loads(json.dumps(good)); f(next(x for x in r if x["id"] == w), r); put(r); return start()
for name, f in (("erased", lambda x, r: x.pop("role")), ("erased with its signature", lambda x, r: (x.pop("role"), x.pop("sig"))), ("replaced", lambda x, r: x.update(role="maker")),
                ("a second row in front of it", lambda x, r: r.insert(0, {k: v for k, v in x.items() if k not in ("role", "sig")})),
                ("the signature of another conversation", lambda x, r: (x.pop("role"), x.update(sig=next(y["sig"] for y in r if y["id"] == cid))))):
    r = spoil(f)
    check(f"role {name}: the conversation does not run, the other one does, the journal names it", not runs(r.get(w)) and runs(r.get(cid)) and any(a == "chat.role.unsigned" and "Вахта" in t and "Вахта" in i18n.tr(t, "en") != t for a, _, t in r.perms.notes)
          and start().perms.notes == [] and not runs(start().get(w)))
r = spoil(lambda x, r: r.append({k: v for k, v in x.items() if k not in ("role", "sig")})); check("a second row behind it changes nothing", r.get(w).meta["role"] == "watcher" and runs(r.get(w)))
r = spoil(lambda x, r: r.append({"id": "new", "title": "чужа", "cwd": str(tmp), "mode": "manual"})); check("a conversation written in by hand does not run", not runs(r.get("new")) and runs(r.get(cid)))

# Порожній режим CLI замінив би режимом із налаштувань користувача
r = spoil(lambda x, r: next(y for y in r if y["id"] == cid).update(mode=""))
check("an emptied mode is a change too", r.get(cid).meta["mode"] == "manual" and [n[0] for n in r.perms.notes] == ["chat.allow.unsigned"])
c = r.get(cid); c.meta["mode"] = None; a = c.argv(); check("…and the CLI is always given a mode", a[a.index("--permission-mode") + 1] == "manual")

# Файла ще не було; стертий файл
other = pathlib.Path(tempfile.mkdtemp()); keep, tmp2 = FILE, tmp
tmp, FILE, ring = other, other / "agent_chats.json", Ring()
start(); put([dict(good[0], allow=["Edit"], mode="auto")]); r = start(); check("a file planted before the first conversation", r.get(good[0]["id"]).meta["allow"] == [] and r.perms.notes and not runs(r.get(good[0]["id"])))
r = start(); c = r.create(cwd=str(tmp)); grant(c, "Bash", LS, always=True); old = FILE.read_text(encoding="utf-8"); FILE.unlink(); start(); FILE.write_text(old, encoding="utf-8")
check("the file was erased: its old copy brings no rules back", start().get(c.meta["id"]).meta["allow"] == [])

# Сховище мовчало на старті, а процес уже працює в підкладеному режимі
r = start(); c = r.create(cwd=str(tmp)); i = c.meta["id"]; x = rows(); next(y for y in x if y["id"] == i).update(mode="auto", allow=["WebFetch"]); put(x)
ring.down = True; r = start(); c = r.get(i); fresh = r.create(cwd=str(tmp)); halted = []; c.alive = lambda: True; c.stop = lambda why="": halted.append(why); ring.down = False
grant(c, "Bash", LS, always=True); time.sleep(0.05)
check("it answers: the process with the planted mode is stopped, the owner's new rule stays without the planted one", halted and c.meta["mode"] == "manual" and c.meta["allow"] == ["Bash: ls"] and start().get(i).meta["allow"] == ["Bash: ls"])
check("a conversation created meanwhile is not suspected", runs(start().get(fresh.meta["id"])))

# Запис зривається, журнал зайнятий
r = start(); c = r.get(i); rep = pathlib.Path.replace
def broken(self, *a): raise OSError("busy")      # noqa: E704
pathlib.Path.replace = broken
try: grant(c, "Bash", RM, always=True); check("a failed save is told", False)      # noqa: E701
except OSError: pass      # noqa: E701
finally: pathlib.Path.replace = rep
for p in list(c.pending.values()): c._settle(p, False, "", "mozok", forced=True)      # noqa: E701
check("the file could not be written: what was confirmed before still is", start().get(i).meta["allow"] == ["Bash: ls"] and start().perms.notes == [])
x = rows(); next(y for y in x if y["id"] == i)["allow"].append("Edit"); put(x); ring.down = True; r = start(); ring.down = False; said = []
r.perms.tell = lambda *a: (_ for _ in ()).throw(OSError("журнал")); r.save(); r.perms.tell = lambda *a: said.append(a[0]); grant(r.get(i), "Bash", LS, always=True)
check("the journal was busy: the save goes on, the line comes later", said == ["chat.allow.unsigned"])

# Перший старт із печаткою, а файл не переписався: розмови не мають через це замовкнути
x = [{k: v for k, v in y.items() if k != "sig"} for y in rows()]; put(x); ring = Ring(); pathlib.Path.replace = broken
try: start()      # noqa: E701
finally: pathlib.Path.replace = rep
r = start(); check("the first sealing did not reach the disk: tried again, nothing is lost", runs(r.get(i)) and r.get(i).meta["allow"] and runs(start().get(i)) and start().perms.notes == [])

# Запис зіпсовано в самому сховищі
ring.d = {k: "{}" for k in ring.d}; r = start(); check("a damaged vault record: no rule is in force, conversations still run", r.get(i).meta["allow"] == [] and runs(r.get(i)) and runs(start().get(i)))

# Підпис зникає й без зловмисника: розмова чекає на людину, а не замовкає назавжди
def stripped(role=None):
    global r
    r = start(); n = r.create(cwd=str(tmp), role=role, title="Без підпису").meta["id"]
    x = rows(); next(y for y in x if y["id"] == n).pop("sig"); put(x); r = start()
    return n
n = stripped("watcher"); c = r.get(n)
check("unsigned: the role is kept as it was, the window is told", c.meta["role"] == "watcher" and c.public()["unsure"] is True and not runs(c) and "unsure" not in r.get(i).public())
try: r.confirm_role(n, ""); check("only what was shown can be confirmed", False)      # noqa: E701
except ChatError: check("only what was shown can be confirmed", not runs(c))      # noqa: E701
check("a planted flag or a removed one does not help", (x := rows(), next(y for y in x if y["id"] == n).pop("unsure"), put(x)) and not runs(start().get(n)))
r = start(); check("confirmed by a person: it runs, also after a restart", r.confirm_role(n, "watcher") and runs(r.get(n)) and runs(start().get(n)) and start().perms.notes == [] and not r.confirm_role(n, "watcher"))
n = stripped(); check("an ordinary conversation is confirmed the same way", not runs(r.get(n)) and r.confirm_role(n, "") and runs(start().get(n)))
r = start(); ring.down = True; n = r.create(cwd=str(tmp)).meta["id"]; ring.down = False; r.save()
check("created while the store was silent: signed by the next save", runs(start().get(n)))
r = start(); ring.d = {}; grant(r.get(n), "Bash", LS, always=True)
check("a new key in the store: every conversation is signed again", all(runs(start().get(y["id"])) for y in rows() if not y.get("unsure")) and start().get(n).meta["allow"] == ["Bash: ls"])

# Знахідки другого проходу
kept_file, kept_ring = FILE.read_text(encoding="utf-8"), dict(ring.d)
u = stripped("watcher")
try: r.branch(u, 1); check("an unconfirmed conversation cannot be branched", False)      # noqa: E701
except ChatError as e: check("an unconfirmed conversation cannot be branched", "підтвердьте" in str(e))      # noqa: E701
x = rows(); y = next(y for y in x if y["id"] == u); y["sig"] = sl.Seal(log, lambda: ring, "T", home="h").sign("chat_role", [json.dumps([u, True, "watcher"], sort_keys=True).encode()])[0]; put(x)
check("a flagged row stays flagged even with a good signature", not runs(start().get(u)))
ring.down = True
try: r.confirm_role(u, "watcher"); check("store silent: a confirmation is not promised", False)      # noqa: E701
except ChatError: check("store silent: a confirmation is not promised", not runs(r.get(u)))      # noqa: E701
ring.down = False; check("…and works once it answers", r.confirm_role(u, "watcher") and runs(start().get(u)))
x = rows(); y = next(y for y in x if y["id"] == u); y.pop("role"); y.pop("sig"); put(x); g = Ring.get_password; at = ring.reads + 2
def blink(self, s, u):
    if self.reads + 1 == at: self.reads += 1; raise RuntimeError("blink")      # noqa: E702
    return g(self, s, u)
Ring.get_password = blink; r = start(); Ring.get_password = g; r.save()
check("the store went silent between two questions: the role is still checked, not signed", not runs(r.get(u)) and "sig" not in next(y for y in rows() if y["id"] == u))
ring.down = True; r = start(); ring.down = False; r.perms.sign([z.meta for z in r.chats.values()]); check("rows not checked yet are not signed", "sig" not in r.get(u).meta and not runs(r.get(u)))
FILE.write_text(kept_file, encoding="utf-8"); ring.d = kept_ring

# Перше запечатування: обірвалось між файлом і сховищем
x = [{k: v for k, v in y.items() if k not in ("sig", "unsure")} for y in rows()]; put(x); ring = Ring(); stamp = sl.Seal.stamp
def dead(self, *a): raise KeyboardInterrupt      # noqa: E704
sl.Seal.stamp = dead
try: start()      # noqa: E701
except KeyboardInterrupt: pass      # noqa: E701
finally: sl.Seal.stamp = stamp
check("stopped between the file and the store: nothing is lost", (r := start()).get(n).meta["allow"] == ["Bash: ls"] and runs(r.get(n)) and runs(start().get(n)))

# Запис обірвано не помилкою диска: відбиток однаково повертається
r = start(); pathlib.Path.replace = lambda self, *a: (_ for _ in ()).throw(KeyboardInterrupt())
try: r.get(n).meta["allow"].append("Edit"); r.save()      # noqa: E702
except KeyboardInterrupt: pass      # noqa: E701
finally: pathlib.Path.replace = rep
check("a save cut short leaves the seal of what is on the disk", start().get(n).meta["allow"] == ["Bash: ls"] and start().perms.notes == [])

# Режим відкинуто саме тоді, коли процес запускався
r = start(); c = r.get(n); c.set_options(mode="acceptEdits") if hasattr(c, "set_options") else r.set_options(n, mode="acceptEdits"); halted = []
r.spawn = lambda *a, **k: c.meta.update(mode="manual"); c.stop = lambda why="": halted.append(why)
try: c.start(); check("the mode was refused while the process was starting", False)      # noqa: E701
except ChatError: check("the mode was refused while the process was starting", bool(halted))      # noqa: E701
print(f"{ok} ok, {fail} fail")
sys.exit(bool(fail))

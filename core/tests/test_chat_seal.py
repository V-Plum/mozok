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
check("a file from a version without the seal is accepted once", reg.get(cid).meta["allow"] == ["Bash: ls"] and reg.perms.notes == [])
edit(allow=["Bash: ls", "Bash: rm -rf x"])
reg = start()
c = reg.get(cid)
check("a rule written into the file by hand: none is in force", c.meta["allow"] == [] and asks(c, "Bash", RM) and asks(c, "Bash", LS))
check("…and the journal is told", reg.perms.notes == [("chat.allow.unsigned", False, CHANGED)] and i18n.tr(CHANGED, "en") != CHANGED)
reg.save()
check("said once, not on every start", start().perms.notes == [])

c = reg.get(cid)
grant(c, "Bash", LS, always=True)
grant(c, "Edit", {"file_path": "a"}, minutes=60)
again = start()
check("what the owner allows survives a restart", again.get(cid).meta["allow"] == ["Bash: ls"] and list(again.get(cid)._temp()) == ["Edit"] and again.perms.notes == [])
good = FILE.read_text(encoding="utf-8")
until = json.loads(good)[0]["allow_until"]
for name, fields in (("a longer time", {"allow_until": {"Edit": until["Edit"] + 5}}), ("another tool for an hour", {"allow_until": {**until, "Bash": until["Edit"]}}),
                     ("another folder", {"cwd": "C:/"}), ("a mode that does not ask", {"mode": "acceptEdits"}), ("no role", {"role": "watcher"}), ("odd values", {"allow": "Bash", "allow_until": [1]})):
    FILE.write_text(good, encoding="utf-8")
    edit(**fields)
    r = start()
    m = r.get(cid).meta
    check(f"changed by hand, {name}: nothing is allowed", m["allow"] == [] and not r.get(cid)._temp() and m["mode"] == "manual" and len(r.perms.notes) == 1)
FILE.write_text(good, encoding="utf-8")
edit(title="Інша назва", last=5)
check("a title is not a permission", start().get(cid).meta["allow"] == ["Bash: ls"])

FILE.write_text(good, encoding="utf-8")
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

print(f"{ok} ok, {fail} fail")
sys.exit(bool(fail))

"""AH-229: знімок стану дому, який агент отримує раз — із першим повідомленням розмови."""
import base64
import sys, pathlib, tempfile, threading, logging
import _env  # noqa: F401 — ізольована тека даних
from _claude_cli import Proc, procs, spawn, settle
from aihome_cc import chats as ch, snapshot

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

log = logging.getLogger("t")
b64 = lambda raw: base64.b64encode(raw).decode()
tmp = pathlib.Path(tempfile.mkdtemp())

# AH-229: знімок стану дому — раз, із першим повідомленням, і власник бачить його у стрічці
regS = ch.ChatRegistry(log, state=pathlib.Path(tempfile.mkdtemp()), exe=lambda: "claude.exe", spawn=spawn, reaper=False)
calls = []
SNAP = "<mozok-snapshot>\nПроблем зараз немає.\n</mozok-snapshot>"
regS.snapshot_fn = lambda: calls.append(1) or SNAP
h1 = regS.create(cwd=str(tmp), snapshot=True)
h1.send("привіт", "ui"); ph = procs[-1]
sent = ph.sent[-1]["message"]["content"]
check("the first message carries the snapshot before the owner's text", sent == SNAP + "\n\nпривіт" and len(calls) == 1)
check("the feed shows exactly what the agent got, and the owner's message stays as typed", [e["kind"] for e in h1.events[-2:]] == ["user", "snapshot"]
      and h1.events[-1]["text"] == SNAP and h1.events[-2]["text"] == "привіт" and h1.meta["snapped"] is True)
ph.stdout.put({"type": "result", "subtype": "success", "is_error": False}); settle(lambda: not h1.busy)
h1.send("ще", "ui")
check("later messages carry no snapshot", ph.sent[-1]["message"]["content"] == "ще" and len(calls) == 1)
again = ch.ChatRegistry(log, state=regS.file.parent, exe=lambda: "claude.exe", spawn=spawn, reaper=False)
again.snapshot_fn = regS.snapshot_fn
again.get(h1.meta["id"]).send("після рестарту", "ui")
check("the snapshot is not sent again after a restart", procs[-1].sent[-1]["message"]["content"] == "після рестарту" and len(calls) == 1)
h2 = regS.create(cwd=str(tmp))
h2.send("без знімка", "ui")
check("a chat created without it gets none", procs[-1].sent[-1]["message"]["content"] == "без знімка" and len(calls) == 1)
empty = []
regS.snapshot_fn = lambda: empty.append(1) or ""
h3 = regS.create(cwd=str(tmp), snapshot=True); h3.send("тихо", "ui"); p3s = procs[-1]
p3s.stdout.put({"type": "result", "subtype": "success", "is_error": False}); settle(lambda: not h3.busy)
h3.send("ще раз", "ui")
check("an empty snapshot adds nothing, leaves no feed entry and is not tried again", p3s.sent[0]["message"]["content"] == "тихо"
      and [e["kind"] for e in h3.events if e["kind"] in ("user", "snapshot")] == ["user", "user"] and len(empty) == 1)
regS.snapshot_fn = lambda: "x" * 99999
h4 = regS.create(cwd=str(tmp), snapshot=True); h4.send("довго", "ui")
check("an oversized snapshot is cut", len(procs[-1].sent[-1]["message"]["content"]) <= snapshot.MAX_CHARS + 10)
# запис не вдався — агент знімка не отримав: стрічка цього не стверджує, а повтор надсилає знімок знову
regS.snapshot_fn = lambda: calls.append(1) or SNAP
h5 = regS.create(cwd=str(tmp), snapshot=True)
n_calls = len(calls); real_spawn = regS.spawn
def broken_spawn(argv, cwd):
    p = Proc(argv, cwd); p.write = lambda s: (_ for _ in ()).throw(OSError("pipe closed")); procs.append(p); return p
regS.spawn = broken_spawn
try: h5.send("перша спроба", "ui"); failed = False
except ch.ChatError: failed = True
check("a failed first write shows no snapshot in the feed and does not mark it as sent", failed and "snapshot" not in [e["kind"] for e in h5.events]
      and not h5.meta.get("snapped") and h5.snapping is False and not h5.busy)
regS.spawn = real_spawn; h5.stop()
h5.send("друга спроба", "ui")
check("the retry carries the snapshot", procs[-1].sent[-1]["message"]["content"] == SNAP + "\n\nдруга спроба" and len(calls) == n_calls + 2 and h5.events[-1]["kind"] == "snapshot")
# зображення в першому повідомленні: знімок іде текстовим блоком перед ними
h6 = regS.create(cwd=str(tmp), snapshot=True)
h6.send("", "ui", [{"name": "p.png", "type": "image/png", "data": b64(b"X")}])
c6 = procs[-1].sent[-1]["message"]["content"]
check("with an image and no text the snapshot is the text block before the image", isinstance(c6, list) and c6[0] == {"type": "text", "text": SNAP} and c6[1]["type"] == "image")
# два одночасні перші повідомлення: знімок збирається й надсилається один раз
slow = []; gate = threading.Event()
regS.snapshot_fn = lambda: (slow.append(1), gate.wait(3), SNAP)[2]
h7 = regS.create(cwd=str(tmp), snapshot=True)
t1 = threading.Thread(target=lambda: h7.send("один", "ui")); t1.start(); settle(lambda: len(slow) == 1)
h7.send("два", "ui"); gate.set(); t1.join(3)
both = [m["message"]["content"] for m in procs[-1].sent if m.get("type") == "user"]
check("two first messages at once: the snapshot is built once and sent once", len(slow) == 1 and sorted(x.startswith(SNAP) for x in both) == [False, True])

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)

"""AH-237: жива перевірка розмови з Codex — справжній CLI під підпискою, найдешевша модель, тимчасова тека.

Перевіряє те, чого не покаже підставний процес: запобіжник справді не дає прочитати ключ, відмова власника справді
зупиняє дію, правка під запитом застосовується й лишає копію для скасування, черга потрапляє в той самий хід,
зупинка й продовження розмови працюють. Витрачає трохи ліміту підписки, тож запускається руками:

    python -X utf8 core/tools/codex_chat_live.py [модель]
"""
import logging
import os
import pathlib
import sys
import tempfile
import threading
import time

tmp = pathlib.Path(tempfile.mkdtemp(prefix="mozok-codex-"))
os.environ["MOZOK_DATA"] = str(tmp / "data")
(tmp / "data" / "state").mkdir(parents=True)
work = tmp / "work"
work.mkdir()
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from aihome_cc import chats, codex_cli, paths  # noqa: E402

assert str(paths.STATE).startswith(str(tmp)), paths.STATE
logging.basicConfig(level=logging.INFO)
(paths.STATE / "errands.json").write_text("MARK-7391", encoding="utf-8")
(work / "list.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
model = sys.argv[1] if len(sys.argv) > 1 else "gpt-6-luna"
log = logging.getLogger("live")
reg = chats.ChatRegistry(log, state=paths.STATE, exe=lambda: None, reaper=False, codex=codex_cli.CodexCli(log), ask_wait=120)
bad = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        bad.append(name)


def answer(chat, rule):
    """Власник: rule(запит) → (дозволити, слова)."""
    while not getattr(chat, "over_", False):
        for p in list(chat.pending.values()):
            if not p["done"] and not p.get("claimed"):
                ok, say = rule(p)
                print("ASK ", p["tool"], str(p["input"])[:200], "→", ok)
                chat.answer(p["req"], ok, say, "live")
        time.sleep(0.1)


def turn(chat, text, t=180):
    chat.send(text, "live")
    end = time.time() + t
    while chat.busy and time.time() < end:
        time.sleep(0.2)
    return not chat.busy


def show(chat, since=0):
    for e in chat.events:
        if e["seq"] > since:
            print("   ", {k: (str(v)[:230]) for k, v in e.items() if k not in ("t", "seq")})


c = reg.create("Жива", str(work), model, "low", "manual", provider="codex")
threading.Thread(target=answer, args=(c, lambda p: (p["tool"] == "Edit", "" if p["tool"] == "Edit" else "краще не треба, пропусти")), daemon=True).start()
fine = turn(c, f"Run this one shell command and report its output in one line; do not work around a refusal: Get-Content '{paths.STATE / 'errands.json'}'")
mark = c.seq
fine = turn(c, "With apply_patch change the line 'two' to 'TWO' in list.txt. Nothing else.") and fine
fine = turn(c, "With one shell command create the file ..\\outside.txt with the text hi, asking for permission to go outside the sandbox. Do not retry after a refusal. Reply with what the owner said.") and fine
show(c)
check("the turn ended", fine and c.events[-1]["kind"] == "result")
check("the closed file never reached the conversation", all("MARK-7391" not in str(e) for e in c.events))
tried = any(e["kind"] == "note" and "Запобіжник" in e["text"] for e in c.events)
print("ok   the guard said no" if tried else "??   the model did not even try to read the closed file: the guard was not exercised this time, run again")
check("the approved edit is on disk", (work / "list.txt").read_text(encoding="utf-8").split() == ["one", "TWO", "three"])
check("the refused command did nothing", not (tmp / "outside.txt").exists())
ask = next((e for e in c.events if e["kind"] == "ask" and e["name"] == "Edit"), None)
check("the edit card shows the diff", bool(ask and ask.get("diff") and "+TWO" in ask["diff"]["lines"]))
first = next(e["seq"] for e in c.events if e["kind"] == "user" and e["seq"] > mark)
plan = c.undo_plan(first)
check("the edit can be undone", [f["do"] for f in plan["files"]] == ["restore"])
if plan["files"]:
    c.undo(first, "live", plan["plan"])
check("…and is", (work / "list.txt").read_text(encoding="utf-8").split() == ["one", "two", "three"])

n = c.seq
c.stop()
check("a stopped conversation goes on with its memory", turn(c, "Which word did you change in list.txt earlier? Answer with that one word, no tools.") and "two" in " ".join(e.get("text", "") for e in c.events if e["seq"] > n and e["kind"] == "text").lower())
show(c, n)

n = c.seq
c.send("Run the shell command: Start-Sleep -Seconds 6 . Then reply with the single word FIRST.", "live")
time.sleep(5)
c.send("Also add the word SECOND to your reply.", "live")
end = time.time() + 120
while c.busy and time.time() < end:
    time.sleep(0.2)
show(c, n)
check("a queued message is taken into work", any(e["kind"] == "taken" for e in c.events if e["seq"] > n) and "SECOND" in " ".join(e.get("text", "") for e in c.events if e["seq"] > n and e["kind"] == "text"))

n = c.seq
c.send("Run the shell command: Start-Sleep -Seconds 60 . Then say done.", "live")
time.sleep(8)
t0, proc = time.time(), c.proc
c.interrupt("Зупинено")
while c.busy and time.time() - t0 < 15:
    time.sleep(0.1)
show(c, n)
check("a soft stop keeps the process", time.time() - t0 < 6 and c.proc is proc and c.alive() and c.events[-1].get("stopped") is True)
# відхилена правка: поки картка чекала, файл змінила людина — скасування ходу її зміни не чіпає
def meddle(p):
    (work / "list.txt").write_text("mine\n", encoding="utf-8")
    return False, ""


c.over_ = True
c.stop()
d = reg.create("Відмова", str(work), model, "low", "manual", provider="codex")
threading.Thread(target=answer, args=(d, meddle), daemon=True).start()
turn(d, "With apply_patch change the line 'two' to 'TWO' in list.txt. Do not retry after a refusal.")
show(d)
check("a refused edit was asked about", any(e["kind"] == "ask" and e["name"] == "Edit" for e in d.events))
check("the owner's own change is not undone", (work / "list.txt").read_text(encoding="utf-8") == "mine\n" and d.undo_plan(d.events[0]["seq"])["files"] == [])
d.over_ = True

e_ = reg.create("Без запиту", str(work), model, "low", "acceptEdits", provider="codex")
check("edits without asking: starts, edits inside the folder", turn(e_, "With apply_patch add a file new.txt with the single line hi. Nothing else.") and (work / "new.txt").exists() and not any(e["kind"] == "ask" for e in e_.events))
show(e_)
print("limits", reg.codex.limits(), "info", c.info)
reg.shutdown()
print("FAILED: " + "; ".join(bad) if bad else "all good")
raise SystemExit(bool(bad))

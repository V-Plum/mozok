"""AH-234: дошка доручень — черга, виконавець, звіт; пропозиція агента чекає на власника, чужу задачу не взяти."""
import json, logging, pathlib, tempfile, threading, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_gateway as gw, agent_guard, board as bd, board_mcp, i18n, state as st, web_push
from aihome_cc.actions import ORIGIN
from aihome_cc.adapters import http_base
from aihome_cc.agents import AgentError

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)
def no(fn, *a, **k):
    """Текст відмови або None, коли її не було."""
    try: fn(*a, **k)
    except (AgentError, gw.GatewayError) as e: return str(e) or "?"

log = logging.getLogger("t"); log.disabled = True
tmp = pathlib.Path(tempfile.mkdtemp())
clock = [1_800_000_000.0]
class Chat:
    def __init__(self, cid, title): self.meta, self.busy, self.pending, self.sent, self.events, self.seq = {"id": cid, "title": title}, False, {}, [], [], 0
    def send(self, text, by):
        if boom["send"] == "early": raise AgentError("CLI не знайдено")
        self.ev("user")                        # як у справжньої розмови: слова людини в стрічці ще до доставки
        if boom["send"]:
            n = self.seq; self.ev("text"); self.ev("error", of=n); raise AgentError("не прийняв повідомлення")
        self.sent.append((text, by)); self.busy = True
    def ev(self, kind, **more): self.seq += 1; self.events.append({"kind": kind, "seq": self.seq, **more})
boom = {"send": False, "create": False}
class Chats:
    chats = {}
    def create(self, title, cwd, model, effort, mode, budget, snapshot):
        if boom["create"]: raise AgentError("Розмов уже забагато")
        c = Chat(f"c{len(self.chats) + 1}", title); c.args = (cwd, model, effort, mode, budget, snapshot)
        self.chats[c.meta["id"]] = c; return c
    def close(self, cid): self.chats.pop(cid)
class Journal:
    rows = []
    def add(self, *a): self.rows.append(a)
f = types.SimpleNamespace(chats=Chats(), journal=Journal(), errands=None)
P = tmp / "board.json"
def fresh(path=P): return bd.Board(f, log, path=path, now=lambda: clock[0])
b = f.board = fresh()
A, B = {"name": "перша", "chat": "", "via": "mcp:x"}, {"name": "друга", "chat": "", "via": "mcp:x"}
state = lambda i: b._get(i)["state"]

# ---- власник і черга ----
t1 = b.save({"name": "  Полагодити\nзвіт ", "body": "рядок 1\r\nрядок 2", "link": "AH-1"}, "ui")
check("owner's task is in the queue at once", t1["state"] == "open" and t1["name"] == "Полагодити звіт" and t1["body"] == "рядок 1\nрядок 2" and t1["by"] == bd.OWNER)
check("bad fields are refused", all(no(b.save, x, "ui") for x in ({}, {"name": " "}, {"name": 5}, {"name": "x" * 200}, {"name": "x", "link": "javascript:alert(1)"},
      {"name": "x", "link": "https://a b"}, {"name": "x", "body": "y" * 5000}, {"id": 99, "name": "x"}, {"id": True, "name": "x"})))
check("a hidden character becomes visible", "\u202e" not in b.save({"name": "a\u202eb"}, "ui")["name"]); b.close(2, "cancelled"); b.remove(2)
check("a task takes an agent, once", b.take(1, A)["state"] == "taken" and "перша" in (no(b.take, 1, B) or "") and no(b.take, 1, A) is None)
check("the same name over another connection is another agent", no(b.take, 1, {**A, "via": "mcp:y"}) and no(b.report, 1, {**A, "via": "mcp:y"}, "done", "x", None))
check("taken text cannot change", no(b.save, {"id": 1, "name": "інше"}, "ui"))
check("only the holder reports", no(b.report, 1, B, "done", "чуже", None) and state(1) == "taken")
check("report needs a known state and text", no(b.report, 1, A, "open", "x", None) and no(b.report, 1, A, [], "x", None) and no(b.report, 1, A, "done", " ", None) and no(b.report, 1, A, "done", "x", "ftp://x"))
b.report(1, A, "waiting", "Який формат?", None)
check("a question reaches the owner's inbox", [(i["id"], i["ask"], i["body"], i["who"]) for i in b.inbox()] == [("board:1:1", True, "Який формат?", "перша")])
b.report(1, A, "waiting", "Який формат?", None)
check("the same question again is no news", b.inbox()[0]["id"] == "board:1:1")
b.report(1, A, "waiting", "Стерти все?", None)
check("a yes to the old question does not land on the new one", "інше питання" in (no(b.answer, 1, "так", "ui", 1) or "") and no(b.answer, 1, "так", "ui") and state(1) == "waiting" and b.inbox()[0]["id"] == "board:1:2")
b.answer(1, "CSV", "ui", 2)
look = lambda who=None: b.for_agent(who)["tasks"][0]
check("the answer waits on the board for its asker only", look(A)["answer"] == "CSV" and "answer" not in look() and "answer" not in look({**A, "via": "mcp:y"}) and "said" not in look(B) and "body" not in look(B) and state(1) == "taken" and no(b.answer, 1, "ще", "ui", 2))
check("a report hands over the answer nobody has read", b.report(1, A, "working", "далі", None)["unread"] == "CSV" and "unread" not in b.report(1, A, "working", "далі", None))
b.report(1, A, "done", "Готово", "https://example.com/pr/1")
row = b.describe()["items"][0]
check("done keeps the result and its link", (row["state"], row["said"], row["out"], row["who"]["name"], row["answer"]) == ("done", "Готово", "https://example.com/pr/1", "перша", None))
check("a closed task takes no reports or takers", no(b.report, 1, A, "working", "x", None) and no(b.take, 1, B) and no(b.close, 1, "done"))
b.release(1)
check("the owner may reopen it, clean", state(1) == "open" and not any(k in b._get(1) for k in ("said", "out", "closed", "taken")) and b._get(1)["who"] is None)

# ---- пропозиції агентів ----
p = b.add(A, "Оновити бібліотеки", "опис", "AH-7", False)
check("an agent's task waits for the owner", p["state"] == "proposed" and "власник ще не погодився" in (no(b.take, p["id"], B) or "") and no(b.give, p["id"], "ui"))
seen = b.for_agent()
check("others see a proposal without its text", [x["name"] for x in seen["proposed"]] == ["Оновити бібліотеки"] and "опис" not in json.dumps(seen, ensure_ascii=False))
check("the same link twice is refused", f"№{p['id']}" in (no(b.add, B, "те саме", "", "AH-7", True) or ""))
b.accept(p["id"])
check("accepted: in the queue, its author stays named", state(p["id"]) == "open" and no(b.accept, p["id"]) and "власник погодився" in next(x["from"] for x in b.for_agent()["tasks"] if x["id"] == p["id"]))
m = b.add(B, "Роблю своє", "", "", True)
check("mine: held by its author at once", m["state"] == "taken" and m["who"]["name"] == "друга")
b.report(m["id"], B, "back", "не встигаю", None)
check("returning one's own task does not put it in the queue for others", state(m["id"]) == "proposed" and no(b.take, m["id"], A))
check("a declined proposal does not come back", no(b.close, b.add(A, "ще", "", "AH-8", False)["id"], "cancelled") is None and "нещодавно зняв" in (no(b.add, B, "ще", "", "AH-8", False) or ""))
w = b.add(B, "чуже", "ОПИС-АГЕНТА", "", True)["id"]; b.report(w, B, "working", "СЛОВА-АГЕНТА", None); dump = lambda who: json.dumps(b.for_agent(who), ensure_ascii=False)
check("an agent's text reaches nobody but its author", "АГЕНТА" not in dump(A) and "ОПИС-АГЕНТА" in dump(B) and "СЛОВА-АГЕНТА" in dump(B))
b.report(w, B, "done", "СЛОВА-АГЕНТА", None); check("nor after it is closed", "АГЕНТА" not in dump(A)); b.remove(w)
b.remove(max(r["id"] for r in b._items)); before = len(b._items); hour = 0
for i in range(60):
    if why := no(b.add, A, f"п{i}", "", "", False):
        if "за годину" not in why: break
        hour += 1; clock[0] += 3601; b.add(A, f"п{i}", "", "", False)
check("agents write a limited number an hour", hour >= 1)
check("agents cannot fill the board", sum(1 for r in b._items if r.get("agent")) == bd.MAX_FROM_AGENTS and no(b.save, {"name": "власникова"}, "ui") is None)
for r in list(b._items):
    if r["name"].startswith("п") or r["name"] == "власникова": b.close(r["id"], "cancelled"); b.remove(r["id"])
check("only a closed task is deleted", no(b.remove, 1) and len(b._items) == before)

# ---- нова розмова ----
g = b.give(1, "ui", "opus", 30); c = f.chats.chats[g["chat"]]
check("given to a chat that asks permission, within its time", c.args == ("", "opus", "", "manual", {"minutes": 30}, True) and "mozok_board_report" in c.sent[0][0] and "рядок 2" in c.sent[0][0] and c.sent[0][1] == "ui")
check("a second press is refused", no(b.give, 1, "ui"))
live = lambda i: next(r for r in b.describe()["items"] if r["id"] == i)["live"]
check("the board follows the chat", live(1) == "working")
c.pending["r"] = {"done": False}; check("chat asks", live(1) == "asks"); c.pending.clear(); c.busy = False; check("turn over without a report", live(1) == "idle")
me = {"name": "будь-що", "chat": g["chat"], "via": ""}
check("an outside session with the chat's name is not the chat", no(b.report, 1, {"name": c.meta["title"], "chat": "", "via": ""}, "done", "x", None))
b.report(1, me, "waiting", "Куди?", None); b.answer(1, "Сюди", "ui", b._get(1)["ask"])
check("the answer goes into the chat", c.sent[-1] == ("Сюди", "ui") and state(1) == "taken")
b.report(1, me, "waiting", "Ще?", None); boom["send"] = True; ask = b._get(1)["ask"]
check("an answer that did not go leaves the question open", no(b.answer, 1, "x", "ui", ask) and b.describe()["items"] and [i["id"] for i in b.inbox() if i["task"] == 1] == [f"board:1:{ask}"] and "answer" not in b._get(1))
no(c.send, "просто тут", "ui"); check("nor does a reply in the chat that did not go", b._state(b._get(1)) == "waiting"); boom["send"] = False
check("an errand does not close a chat that asks", b.asks(g["chat"]) and not b.asks("c0"))
c.ev("user"); c.ev("dropped", of=[c.seq]); check("nor one that was dropped from the queue", b._state(b._get(1)) == "waiting")
clock[0] += 5; c.send("пишу просто тут", "ui"); seen = next(r for r in b.describe()["items"] if r["id"] == 1)
check("a reply in the chat itself closes the question", seen["state"] == "taken" and not [i for i in b.inbox() if i["task"] == 1] and not b.asks(g["chat"]) and no(b.answer, 1, "x", "ui", ask) and state(1) == "waiting")
[c.ev("text") for _ in range(60)]; b.inbox(); c.events.clear(); check("and stays closed when the feed is trimmed", b.inbox() == [] or all(i["task"] != 1 for i in b.inbox()))
clock[0] += 5; b.report(1, me, "waiting", "Ще?", None); check("asked again after that: a new question", b._get(1)["ask"] == ask + 1)
f.chats.chats.pop(g["chat"])
check("a closed chat: said so, and the task can go back", live(1) == "gone" and no(b.answer, 1, "x", "ui", ask + 1) and b.release(1)["state"] == "open")
for k, how in (("create", True), ("send", "early"), ("send", True)):
    boom[k] = how; n = len(f.chats.chats)
    check(f"failed {k}: back in the queue, no empty chat", no(b.give, 1, "ui") and state(1) == "open" and b._get(1)["who"] is None and len(f.chats.chats) == n); boom[k] = False

# ---- одночасно ----
got = []
ts = [threading.Thread(target=lambda i=i: got.append(no(b.take, 1, {"name": f"s{i}", "chat": "", "via": "v"}) is None)) for i in range(12)]
[t.start() for t in ts]; [t.join() for t in ts]
check("of twelve at once one gets it", got.count(True) == 1); b.release(1)

# ---- файл ----
again = fresh()
check("the board survives a restart", [r["id"] for r in again._items] == [r["id"] for r in b._items] and again._next == b._next)
def on_disk(rows, nxt=50):
    q = tmp / f"b{len(list(tmp.iterdir()))}.json"; q.write_text(json.dumps({"next": nxt, "items": rows}), encoding="utf-8"); return q
R = {"id": 3, "name": "x", "state": "taken", "by": "a", "created": 1, "who": None}
r3 = fresh(on_disk([R]))._items[0]
check("a chat that was never created: the task is back", r3["state"] == "open" and r3["note"] == bd.INTERRUPTED and i18n.tr(r3["note"], "en") != r3["note"])
q = on_disk([R, dict(R), {**R, "id": 4, "state": "?"}, 7, {**R, "id": 5, "who": 1}, {**R, "id": 7, "who": {"name": "a", "chat": [], "via": ""}}, {**R, "id": 6, "state": "done", "closed": float("nan")}])
check("broken rows are dropped, with a copy", [r["id"] for r in fresh(q)._items] == [3] and list(tmp.glob(q.stem + ".*.bad")))
q = tmp / "junk.json"; q.write_text("{", encoding="utf-8")
check("a broken file is kept aside", fresh(q)._items == [] and list(tmp.glob("junk.*.bad")))
q = tmp / "dir.json"; q.mkdir()
check("an unreadable file is never overwritten", "не читається" in (no(fresh(q).save, {"name": "x"}, "ui") or ""))
real, b.path = b.path, tmp / "junk.json" / "no" / "b.json"
was = json.dumps(b._items)
check("not written — not changed", no(b.save, {"name": "загублена"}, "ui") and json.dumps(b._items) == was); b.path = real
k = fresh(tmp / "many.json")
for i in range(bd.KEEP_CLOSED + 5):
    clock[0] += 1; k.close(k.save({"name": f"{i}"}, "ui")["id"], "done")
check("old closed tasks go, oldest first", len(k._items) == bd.KEEP_CLOSED and k._items[0]["name"] == "5")

k2 = fresh(tmp / "own.json"); k2.close(k2.save({"name": "власникова"}, "ui")["id"], "done")
for i in range(70):
    clock[0] += 250; r = k2.add(A, f"{i}", "", "", True); k2.report(r["id"], A, "done", "x", None)
check("agents' own closed tasks do not push out the owner's", len(k2._items) == bd.KEEP_AGENT_CLOSED + 1 and k2._items[0]["name"] == "власникова")
clock[0] += 3601; r = k2.add(A, "питає", "", "", True)
q1 = lambda x, who, n=20: sum(no(k2.report, x["id"], who, "waiting", f"?{i}", None) is None for i in range(n))
check("questions are capped", q1(r, A) == bd.TASK_ASKS_PER_HOUR)
A2 = {**A, "name": "інше ім'я"}; more = [k2.add(A2, f"m{i}", "", "", True) for i in range(3)]; Y = {**B, "via": "mcp:y"}; mine = k2.add(Y, "y", "", "", True)
check("one connection does not eat the others' questions, whatever it calls itself", sum(q1(x, A2) for x in more) == bd.ONE_PER_HOUR - bd.TASK_ASKS_PER_HOUR and q1(mine, Y, 1) == 1)
k3 = fresh(tmp / "decl.json"); k3.close(k3.add(A, "ні", "", "AH-5", False)["id"], "cancelled")
for i in range(30):
    clock[0] += 400; x = k3.add(A, f"{i}", "", "", True); k3.report(x["id"], A, "done", "x", None)
check("a refusal is remembered even after many other tasks", "нещодавно" in (no(k3.add, B, "ні", "", "AH-5", False) or ""))
clock[0] += bd.DECLINED_FOR; check("but not for ever", no(k3.add, B, "ні", "", "AH-5", False) is None)

# ---- інструменти ----
G = gw.AgentGateway(f, log)
call = lambda t, a, who="mcp:x", **kw: G.call(t, a, who, **kw)
check("tools are in the catalogue", all(t in gw.TOOLS for t in board_mcp.MCP_TOOLS) and gw.TOOLS["board_list"]["read"])
check("a session outside has to name itself", "who" in (no(call, "board_take", {"id": 1}) or ""))
r = call("board_take", {"id": 1, "who": "перша"})
check("taking runs at once and hands over the text", r["status"] == "ok" and "рядок 2" in r["result"] and state(1) == "taken" and Journal.rows[-1][:2] == ("mcp:x", "board.take"))
n = len(Journal.rows); call("board_report", {"id": 1, "state": "working", "text": "пишу", "who": "перша"})
check("a progress line stays out of the journal", len(Journal.rows) == n and b._get(1)["said"] == "пишу")
check("bad arguments are refused in words", all(no(call, *x) for x in (("board_take", {"id": "1", "who": "a"}), ("board_take", {"id": True, "who": "a"}), ("board_report", {"id": 1, "state": {}, "text": "x", "who": "перша"}),
      ("board_add", {"name": "x", "mine": "yes", "who": "a"}), ("board_add", {"who": "a"}), ("board_take", {"id": 1, "who": 5}))))
check("the watcher reads the board and changes nothing", call("board_list", {}, role="watcher")["status"] == "ok" and no(call, "board_take", {"id": 1, "who": "a"}, role="watcher") and no(call, "board_list", {}, role="network"))
f.chats.chats["c9"] = Chat("c9", "Моя розмова"); b.release(1)
tok = ORIGIN.set({"chat": "c9"})
call("board_take", {"id": 1, "who": "хтось інший"})
check("a Mozok chat is named by the core, not by itself", b._get(1)["who"] == {"name": "Моя розмова", "chat": "c9", "via": ""} and any(x.get("yours") for x in call("board_list", {})["result"]["tasks"]))
ask = call("board_report", {"id": 1, "state": "done", "text": "усе стерто"}, role="maker")
ORIGIN.reset(tok); f.chats.chats["c8"] = Chat("c8", "Друга"); tok = ORIGIN.set({"chat": "c8"})
ask2 = call("board_report", {"id": 1, "state": "done", "text": "усе стерто"}, role="maker"); ORIGIN.reset(tok)
check("maker: a report that cannot pass never becomes a card", no(call, "board_report", {"id": 1, "state": "finished", "text": "x", "who": "a"}, role="maker") and no(call, "board_report", {"id": 1, "state": "done", "text": "x" * 9000, "who": "a"}, role="maker"))
s1, s2 = (G._plan("board_add", {"name": "n", **m_})[4] for m_ in ({}, {"mine": True}))
check("maker: a proposal and one's own work look different, in English too", s1 != s2 and all("запис" not in i18n.tr(s_, "en") for s_ in (s1, s2, "Змінюється лише запис на дошці доручень. [done] усе")))
cards = {r["id"]: r for r in G.approvals.pending()}
check("maker: the card says what is reported, and two chats never share one", ask["approval_id"] != ask2["approval_id"] and all("[done] усе стерто" in cards[a["approval_id"]]["summary"] for a in (ask, ask2)))
check("nobody outside reports for the chat", no(call, "board_report", {"id": 1, "state": "done", "text": "x", "who": "Моя розмова"}))

# ---- навколо ----
b.release(1); b.take(1, A); b.report(1, A, "waiting", "Питання?", None)
marks = st.badges(types.SimpleNamespace(), [], b.inbox())
check("badges: a question is a warning", marks["agents"]["level"] == "warn" and marks["inbox"]["level"] == "warn")
check("a device without the full level sees no board", st.trim({"inbox": b.inbox()}, "act")["inbox"] == [] and any("board.take".startswith(x) for x in http_base.AGENT_ROWS))
check("with agents off the board takes no changes", http_base.agent_path("/api/v1/board", "POST") and not http_base.agent_path("/api/v1/board", "GET"))
check("the state file is closed to agents", "board" in agent_guard.STATE_FILES)
check("push wording", web_push.wording(b.inbox()[-1], "en")[0] in ("An agent proposes a task", "The agent asks", i18n.tr("Агент питає", "en")))
f.errands = types.SimpleNamespace(describe=lambda: {"items": [{"id": "e", "title": "Ранок", "running": True, "chat": "c1", "paused": False, "next": 5, "last": None},
                                                              {"id": "o", "title": "Старе", "running": False, "chat": None, "paused": False, "last": {"at": 1, "ok": True}}]})
check("scheduled errands stand beside the tasks", [(x["id"], x["running"]) for x in b.describe()["runs"]] == [("e", True)])
check("journal lines are translated, names are not", i18n.tr("Задача №1 «видалено»: зроблено", "en") == "Task #1 “видалено”: done")
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

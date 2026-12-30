"""Колектор окремим процесом (AH-182): справжній підпроцес, підроблений Home Assistant, база — у тимчасовій теці."""
import asyncio, datetime, gzip, json, logging, os, pathlib, sys, threading, time, types
import _env

SRC = pathlib.Path(os.environ.get("MOZOK_TEST_HOUSE", r"C:\AIHome")) / "behavior" / "collector.py"
if not SRC.is_file():
    print("0 ok, 0 fail (у цьому домі немає collector.py)"); raise SystemExit(0)
house = _env.DATA / "home"; beh = house / "behavior"; (beh / "state").mkdir(parents=True); (house / "watchdog").mkdir()
text = SRC.read_text(encoding="utf-8").replace('BASE = r"C:\\AIHome"', f'BASE = r"{house}"\nMUTEX = "MozokTestCollector{os.getpid()}"').replace("FLUSH_SEC = 15 ", "FLUSH_SEC = 1 ").replace("BACKFILL_MIN_SEC = 60", "BACKFILL_MIN_SEC = 1")
assert str(house) in text and "FLUSH_SEC = 1 " in text and "BACKFILL_MIN_SEC = 1\n" in text
(beh / "collector.py").write_text(text, encoding="utf-8")
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.http11 import Response

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name, flush=True)

EID = "binary_sensor.door"
class HA:
    """Стан дверей перемикається 20 разів на секунду; історія пам'ятає все, навіть коли колектора немає."""
    def __init__(self): self.hist = []; self.subs = set(); self.state = "off"; self.on = True; self.port = None
    async def client(self, ws):
        await ws.send('{"type":"auth_required"}'); await ws.recv(); await ws.send('{"type":"auth_ok"}')
        try:
            async for raw in ws:
                m = json.loads(raw); res = []
                if m["type"] == "config/entity_registry/list": res = [{"entity_id": EID, "platform": "mqtt"}]
                elif m["type"] == "history/history_during_period":
                    a = datetime.datetime.fromisoformat(m["start_time"]).timestamp(); b = datetime.datetime.fromisoformat(m["end_time"]).timestamp()
                    before = [x for x in self.hist if x[0] <= a][-1:]
                    res = {EID: [{"s": s, "lc": t, "a": {}} for t, s in before + [x for x in self.hist if a < x[0] <= min(b, time.time() - 2)]]}   # recorder пише з запізненням
                await ws.send(json.dumps({"id": m["id"], "type": "result", "success": True, "result": res}))
                if m["type"] == "subscribe_events": self.subs.add(ws)
        finally: self.subs.discard(ws)
    def http(self, conn, req):
        if req.path == "/api/states":
            body = json.dumps([{"entity_id": EID, "state": self.state, "attributes": {}}]).encode()
            return Response(200, "OK", Headers([("Content-Length", str(len(body)))]), body)
    async def main(self):
        async with serve(self.client, "127.0.0.1", 0, process_request=self.http) as s:
            self.port = s.sockets[0].getsockname()[1]
            while True:
                await asyncio.sleep(0.05)
                if not self.on: continue
                old, self.state = self.state, "on" if self.state == "off" else "off"; now = time.time(); self.hist.append((now, self.state))
                msg = json.dumps({"id": 1, "type": "event", "event": {"time_fired": datetime.datetime.fromtimestamp(now, datetime.timezone.utc).isoformat(), "data": {"entity_id": EID, "new_state": {"state": self.state, "attributes": {}}, "old_state": {"state": old}}}})
                for ws in list(self.subs):
                    try: await ws.send(msg)
                    except Exception: pass
ha = HA(); threading.Thread(target=lambda: asyncio.run(ha.main()), daemon=True).start()
while not ha.port: time.sleep(0.05)
os.environ.update(MOZOK_HOUSE=str(house), HA_WS=f"ws://127.0.0.1:{ha.port}/api/websocket", HA_TOKEN="x" * 50, FRIGATE_API="http://127.0.0.1:9", MOZOK_RECORDER_LAG="5")
from aihome_cc import paths; paths.HOUSE = house; paths.LOGS.mkdir(exist_ok=True)
from aihome_cc import collector_proc as proc
from aihome_cc.engines import collector_engine, collector_client as cc
collector_engine._BEHAVIOR_DIR = str(beh)
logging.getLogger("websockets").setLevel(logging.CRITICAL)
log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
cc.POLL = 0.3; cc.BACKOFF = (1, 1); cc.START_GRACE = 3; cc.MISSES = 3

class Facade:
    def __init__(self): self.engines = {}; self.lifecycle = types.SimpleNamespace(closing=None)
    def update_engine(self, n, p): self.engines[n] = {**self.engines.get(n, {}), **p}
class Core:
    """Ядро: лише двигун колектора."""
    def __init__(self):
        self.f = Facade(); self.c = cc.CollectorClient(self.f, log); self.stop = None
        self.t = threading.Thread(target=lambda: asyncio.run(self.go())); self.t.start()
    async def go(self): self.stop, self.loop = asyncio.Event(), asyncio.get_running_loop(); await self.c.run(self.stop)
    def end(self, how): self.f.lifecycle.closing = how; self.loop.call_soon_threadsafe(self.stop.set); self.t.join(15)
    def tel(self): return (self.f.engines.get("collector") or {}).get("telemetry") or {}
def wait(cond, sec=20):
    t = time.time()
    while time.time() - t < sec:
        if cond(): return True
        time.sleep(0.1)
    return False
STORE = beh / "store"
def rows(eid=EID): return [json.loads(l) for p in STORE.glob("events-*.jsonl") for l in p.read_text(encoding="utf-8").splitlines() if eid in l]
def steady(n=15): k = len(rows()); return wait(lambda: len(rows()) >= k + n)

k1 = k2 = k3 = None
try:
    k1 = Core(); check("process starts and writes", wait(lambda: k1.tel().get("live")) and steady())
    pid = k1.tel()["pid"]; check("it is a separate process", pid != os.getpid() and k1.f.engines["collector"]["health"] == "ok")
    # друга копія
    import subprocess
    second = subprocess.run([sys.executable, "-m", "aihome_cc.collector_proc"], cwd=str(_env.CORE), capture_output=True, timeout=30)
    check("a second copy refuses to run", second.returncode == proc.BUSY)
    # пауза
    k1.c.set_pause(True, "ui"); check("pause reaches the process", wait(lambda: k1.f.engines["collector"]["health"] == "paused", 8))
    time.sleep(1.2); n = len(rows()); time.sleep(1.5); check("nothing is written while paused", len(rows()) == n)
    k1.c.set_pause(False, "ui"); check("resumed, the gap was read from history", wait(lambda: any(r.get("bf") for r in rows())) and steady())
    # налаштування і семантика
    now = k1.c.apply_settings({"retention_days": 400}); check("settings saved and sent", now["retention_days"] == 400 and json.loads(k1.c.settings_file.read_text())["retention_days"] == 400)
    check("semantics reload answers", k1.c.reload_semantics() == 0)
    # перезапуск ядра
    k1.end("restarting"); n = len(rows()); check("core is gone, collection goes on", steady(20))
    k2 = Core(); check("new core adopts the running process", wait(lambda: k2.tel().get("pid") == pid) and k2.c.starts == 0)
    # вбивство посеред запису
    p = next(STORE.glob("events-*.jsonl")); before = len(rows())
    os.kill(pid, 9); time.sleep(0.5)
    with open(p, "ab") as f: f.write(b'{"ts": "2026-12-26T10:00:00+00:00", "eid": "binary_sen')
    check("killed process is replaced", wait(lambda: k2.tel().get("pid") not in (None, pid) and k2.tel().get("live"), 25) and steady())
    lines = p.read_text(encoding="utf-8").splitlines()
    check("every line of the day is whole", all(json.loads(l) for l in lines) and len(rows()) > before)
    check("the torn tail is kept aside", b"binary_sen" in (STORE / "torn.log").read_bytes())
    check("a gap is marked and filled", any(r["backfilled"] > 0 for r in rows("collector.gap")))
    # жодної зміни не загублено й не записано двічі (крім секунд навколо вбивства)
    k2.end("stopped"); pid2 = k2.c.pid
    check("deliberate exit stops the process", wait(lambda: proc.call({"op": "status"}, 1) is None, 10))
    last = rows()[-1]["ts"]; time.sleep(2.5)
    k3 = Core(); check("start after exit", wait(lambda: k3.tel().get("live")) and steady())
    ha.on = False; time.sleep(2.5)
    per = {}
    for r in rows(): per[r["ts"]] = per.get(r["ts"], 0) + 1
    check("no pile-up of events in one second", max(per.values()) <= 70)
    got, want = len(rows()), len([1 for t, _ in ha.hist if t >= datetime.datetime.fromisoformat(rows()[0]["ts"]).timestamp()])
    check(f"written {got} of {want} changes", want - 25 <= got <= want + 25)
    old = k3.tel()["pid"]; k3.c.restart(); check("restart action", wait(lambda: k3.tel().get("pid") not in (None, old)))
    # новий код
    old = k3.tel()["pid"]; os.utime(beh / "collector.py", (time.time() + 5,) * 2)
    check("new code replaces the process", wait(lambda: k3.tel().get("pid") not in (None, old)))
finally:
    for k in (k1, k2, k3):
        if k and k.t.is_alive(): k.end("stopped")
    proc.call({"op": "stop"}, 3); time.sleep(1)

# ---- процес із «чужим» відбитком не перезапускається по колу (26.12: ядро під pythonw, процес під python) ----
exe, fp0 = sys.executable, proc.fingerprint(); sys.executable = r"C:\\x\\pythonw.exe"
check("fingerprint does not depend on the interpreter", proc.fingerprint() == fp0); sys.executable = exe
c = cc.CollectorClient(Facade(), log, call=lambda r, t=0: {"ok": True, "pid": 7, "fp": "other", "beat": time.time(), "started": 1, "engine": {}})
spawned = []
c._stop_child = lambda: None
c._spawn = lambda: (spawned.append(1), setattr(c, "_spawn_fp", proc.fingerprint()))
for _ in range(4): c._tick()
check("old code is replaced once, not in a loop", len(spawned) == 1)

iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat()
check("a queued event keeps its own time", collector_engine.fired_late(iso(1000), 1015) == iso(1000) and collector_engine.fired_late(iso(1000), 1001) is None and collector_engine.fired_late(None) is None)

# ---- repair ----
d = _env.DATA / "r"; d.mkdir(); L = b'{"a":1}\n' * 1000
def gz(name, data): (d / name).write_bytes(gzip.compress(data))
(d / "events-2026-01-01.jsonl").write_bytes(L); (d / "events-2026-01-01.jsonl.gz").write_bytes(gzip.compress(L)[:-9])
(d / "events-2026-01-02.jsonl").write_bytes(L); gz("events-2026-01-02.jsonl.gz", L)
(d / "events-2026-01-03.jsonl").write_bytes(L); gz("events-2026-01-03.jsonl.gz", b'{"b":2}\n')
(d / "events-2026-01-05.jsonl").write_bytes(L); (d / "events-2026-01-04.jsonl").write_bytes(b"")
check("three repairs", proc.repair(str(d), log, today="2026-01-05") == 2)
check("broken archive rebuilt", gzip.decompress((d / "events-2026-01-01.jsonl.gz").read_bytes()) == L and not (d / "events-2026-01-01.jsonl").exists())
check("finished archive: the leftover goes", not (d / "events-2026-01-02.jsonl").exists() and gzip.decompress((d / "events-2026-01-02.jsonl.gz").read_bytes()) == L)
check("different content: both stay", (d / "events-2026-01-03.jsonl").read_bytes() == L and gzip.decompress((d / "events-2026-01-03.jsonl.gz").read_bytes()) == b'{"b":2}\n')
check("today is untouched", (d / "events-2026-01-05.jsonl").read_bytes() == L)
print(f"{ok} ok, {fail} fail", flush=True)
logging.shutdown()
import shutil; shutil.rmtree(_env.DATA, ignore_errors=True)
os._exit(1 if fail else 0)

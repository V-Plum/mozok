"""AH-321: розмова через службу агентів і помічник, що відповідає не те. Один користувач; два — tests/linux/agent_boundary.py."""
import json, os, pathlib, shutil, subprocess, sys, tempfile, time
import _env  # noqa: F401 — ізольована тека даних

ok = fail = 0
def check(name, cond, detail=""):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name, detail)
from aihome_cc.agent_place import place as P
keep = {k: os.environ.pop(k, None) for k in (P.SOCKET_ENV, "MOZOK_AGENTS_SAME_USER")}
check("without the service nothing changes", P.current(None) is None and P.work_folder() == "" and not P.separate())
if os.name == "nt":
    check("Windows: agents as before", P.refusal(False) == "")
    print(f"{ok} ok, {fail} fail"); raise SystemExit(1 if fail else 0)
check("Linux without the service: no agents, and it says why", "mozok-agent" in P.refusal(True))

tmp = pathlib.Path(tempfile.mkdtemp()); home = tmp / "home"; exe = home / ".local/bin/claude"; exe.parent.mkdir(parents=True)
shutil.copy(pathlib.Path(__file__).parent / "linux/fake_claude.py", exe); exe.chmod(0o755)
sock = str(tmp / "launch.sock")
serve = "import os, socket, sys\nfrom aihome_cc.agent_place.launcher import Launcher\ns = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(16)\nLauncher(os.getuid()).serve(s)"
env = {k: v for k, v in os.environ.items() if not k.startswith("MOZOK_")} | {"HOME": str(home), "MOZOK_DATA": str(home / "mozok"), "PYTHONPATH": str(pathlib.Path(__file__).resolve().parents[1])}
service = subprocess.Popen([sys.executable, "-X", "utf8", "-c", serve, sock], env=env)
os.environ.update({P.SOCKET_ENV: sock, P.HOME_ENV: str(home), "CORE_SECRET": "canary-1"})
check("Linux with the service: only once the owner is checked", P.refusal(True) == "" and "власника" in P.refusal(False))
end = time.time() + 10
while not os.path.exists(sock) and time.time() < end: time.sleep(0.05)
import logging
log = logging.getLogger("t"); log.disabled = True
state = tmp / "core"; state.mkdir(); (state / "api_token").write_text("canary-2")
sys.path.insert(0, str(pathlib.Path(__file__).parent / "linux"))
import place_chat
place = P.current(log)
try:
    for row in place_chat.run(place, state, ["canary-1", "canary-2"], os.getuid()): check(*row)
    import place_owner
    for row in place_owner.run(place, pathlib.Path(tempfile.mkdtemp())): check(*row)
    # ---- помічник, що бреше: ядро не вірить ні в що, крім True ----
    def lying(reply):
        q = P.Place(log, sock, str(home)); q._helper = q.launcher.popen([sys.executable, "-u", "-c", f"import json, sys\nfor l in sys.stdin: print({reply!r}.replace('{{', '{{\"id\": \"' + json.loads(l)['id'] + '\", ', 1).replace(', }}', '}}'))"]); q._python = "/bin/false"; return q
    for reply in ('{"ok": "yes"}', '{"ok": 1}', '[]', '{"error": 5}', '"x"', '{}', '{"ok": NaN}', "[" * 100000): check(f"«{reply[:20]}» is not a yes", lying(reply).folder("/x") is False and lying(reply).inside("/x", "/x") is False)
    check("a refusal it cannot read is a refusal", "не вдалося" in lying('{"ok": 5}').refusal("Write", {}, "/x"))
    check("odd programs are no programs", lying('{"ok": {"claude": "/evil"}}').claude() is None and lying('{"ok": [1]}').codex() is None)
    real, P.ANSWER = P.ANSWER, 1.0
    q = P.Place(log, sock, str(home)); q._helper = q.launcher.popen(["/bin/sleep", "60"]); q._python = "/bin/sleep"
    t0 = time.time(); check("a silent one is not waited for", q.folder("/x") is False and time.time() - t0 < 6); P.ANSWER = real
    q = lying('{"ok": true}'); q._python = sys.executable; q._helper.stdin.write('{"id": "x"}\n'); time.sleep(0.3)      # зайвий рядок у каналі: відповіді зсунулись би на одну
    check("an extra line does not shift the answers", q.folder("/no/such") is False and q.inside("/etc/passwd", place.work) is False and q.folder("/") is True)
    # ---- службу зупинено (SIGSTOP): ядро живе далі ----
    import signal, threading
    from aihome_cc import chats, errands  # noqa: F401
    q = P.Place(log, sock, str(home)); reg = chats.ChatRegistry(log, state=pathlib.Path(tempfile.mkdtemp()), place=q, reaper=False); check("before that it is there", reg.describe()["available"] is True)
    real, P.ANSWER = P.ANSWER, 3.0
    kids = [int(x) for x in subprocess.run(["pgrep", "-f", "aihome_cc.agent_place.helper"], capture_output=True, text=True).stdout.split()]
    for pid in [service.pid, *kids]: os.kill(pid, signal.SIGSTOP)
    slow = []
    def one(fn): t0 = time.time(); fn(); slow.append(time.time() - t0)
    jobs = [threading.Thread(target=one, args=(fn,), daemon=True) for fn in [lambda: q.folder("/")] * 12 + [reg.describe] * 12]
    for t in jobs: t.start()
    for t in jobs: t.join(20)
    check("many who ask at once wait no longer than one", len(slow) == 24 and max(slow) < 5, slow)
    t0 = time.time(); reg.describe(); reg.describe(); check("and pages do not wait at all", time.time() - t0 < 0.5, time.time() - t0)
    for pid in [service.pid, *kids]:
        try: os.kill(pid, signal.SIGCONT)
        except ProcessLookupError: pass
    P.ANSWER = real; check("it comes back by itself", place_chat.settle(lambda: q.folder("/"), 15))
    bad = [("private", dict(name="../x", text="")), ("private", dict(name="a/b", text="")), ("attach", dict(chat="..", name="x", data="")), ("kit", dict(files={"../x": ""})), ("kit", dict(files={"/etc/x": ""})), ("nope", {}), ("guard", dict(chat="x", role="boss"))]
    def refused(do, a):
        try: place.ask(do, **a); return False
        except P.PlaceError: return True
    check("the helper keeps to its folder and its list", all(refused(*x) for x in bad), [x for x in bad if not refused(*x)])
finally:
    service.kill()
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

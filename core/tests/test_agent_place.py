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
    # ---- помічник, що бреше: ядро не вірить ні в що, крім True ----
    def lying(reply):
        q = P.Place(log, sock, str(home)); q._helper = q.launcher.popen([sys.executable, "-u", "-c", f"import sys\nfor _ in sys.stdin: print({reply!r})"]); q._answers = iter(q._helper.stdout); return q
    for reply in ('{"ok": "yes"}', '{"ok": 1}', '[]', '{"error": 5}', '"x"', '{}'): check(f"«{reply}» is not a yes", lying(reply).folder("/x") is False and lying(reply).inside("/x", "/x") is False)
    check("a refusal it cannot read is a refusal", "не вдалося" in lying('{"ok": 5}').refusal("Write", {}, "/x"))
    check("odd programs are no programs", lying('{"ok": {"claude": "/evil"}}').claude() is None and lying('{"ok": [1]}').codex() is None)
    real, P.ANSWER = P.ANSWER, 1.0
    q = P.Place(log, sock, str(home)); q._helper = q.launcher.popen(["/bin/sleep", "60"]); q._answers = iter(q._helper.stdout); q._python = "/bin/false"
    t0 = time.time(); check("a silent one is not waited for", q.folder("/x") is False and time.time() - t0 < 6); P.ANSWER = real
    bad = [("private", dict(name="../x", text="")), ("private", dict(name="a/b", text="")), ("attach", dict(chat="..", name="x", data="")), ("kit", dict(files={"../x": ""})), ("kit", dict(files={"/etc/x": ""})), ("nope", {}), ("guard", dict(chat="x", role="boss"))]
    def refused(do, a):
        try: place.ask(do, **a); return False
        except P.PlaceError: return True
    check("the helper keeps to its folder and its list", all(refused(*x) for x in bad), [x for x in bad if not refused(*x)])
finally:
    service.kill()
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

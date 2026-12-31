"""Тести збирача стану сесій (AH-166): розбір рядка стану й хуків, файл налаштувань, зведення в реєстрі."""
import sys, json, time, logging, pathlib, tempfile, subprocess
import os
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agents as ag, agent_status as st
from aihome_cc.os_process import NO_WINDOW, login_shell

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
STATUS = {"session_id": "s1", "session_name": "Тест", "version": "2.1.358",
          "model": {"id": "claude-fable-5-2", "display_name": "Fable 5.2"}, "effort": {"level": "medium"},
          "cost": {"total_cost_usd": 0.5, "total_api_duration_ms": 1200, "total_lines_added": 3, "total_lines_removed": 1},
          "context_window": {"used_percentage": 17, "context_window_size": 1000000, "total_input_tokens": 69042},
          "fast_mode": False,
          "rate_limits": {"five_hour": {"used_percentage": 45, "resets_at": time.time() + 3600},
                          "seven_day": {"used_percentage": 67, "resets_at": time.time() + 86400},
                          "seven_day_fable": {"used_percentage": 51, "resets_at": time.time() - 5},
                          "junk": "x"}}

# ---- розбір ----
s = {}
line = st.apply_status(s, STATUS, 100.0)
check("status line", line == "Fable 5.2 · medium · 17%")
check("status fields", s["model"] == {"id": "claude-fable-5-2", "name": "Fable 5.2"} and s["effort"] == "medium"
      and s["context"] == {"pct": 17, "size": 1000000, "tokens": 69042} and s["cost"]["usd"] == 0.5 and s["updated"] == 100.0)
lim = st.limits_of(STATUS)
check("limits parsed, junk dropped", set(lim) == {"five_hour", "seven_day", "seven_day_fable"} and lim["five_hour"]["used"] == 45)
check("no limits → empty", st.limits_of({}) == {} and st.apply_status({}, {}, 1.0) == "")

st.apply_hook(s, {"hook_event_name": "SessionStart"}, 101.0)
s["mode"] = "plan"
st.apply_hook(s, {"hook_event_name": "SessionStart", "source": "compact"}, 100.5)
check("compact keeps mode", s["mode"] == "plan" and s["turns"] == 0)
st.apply_hook(s, {"hook_event_name": "SessionStart", "source": "resume"}, 101.0)
check("new process forgets mode", s["mode"] is None)
check("session start", s["working"] is False and s["subagents"] == {} and s["model"]["name"] == "Fable 5.2")
st.apply_hook(s, {"hook_event_name": "UserPromptSubmit", "permission_mode": "auto"}, 102.0)
check("turn counted", s["turns"] == 1)
check("prompt → working", s["working"] is True and s["mode"] == "auto" and s["since"] == 102.0)
st.apply_hook(s, {"hook_event_name": "SubagentStart", "agent_id": "a1", "agent_type": "Explore"}, 103.0)
st.apply_hook(s, {"hook_event_name": "SubagentStart", "agent_id": "a2", "agent_type": "Plan"}, 103.5)
check("subagents tracked", set(s["subagents"]) == {"a1", "a2"} and s["subagents"]["a1"]["type"] == "Explore")
st.apply_hook(s, {"hook_event_name": "Notification", "message": "Claude needs your permission"}, 104.0)
check("attention", s["attention"]["text"].startswith("Claude needs"))
st.apply_status(s, STATUS, 105.0); check("attention kept for 3 s", s["attention"] is not None)
st.apply_status(s, STATUS, 108.0); check("attention cleared by progress", s["attention"] is None)
st.apply_hook(s, {"hook_event_name": "SubagentStop", "agent_id": "unknown", "agent_type": "",
                  "background_tasks": [{"id": "a1", "type": "subagent"}, {"id": "a2", "type": "subagent"}]}, 109.0)
check("foreign subagent stop ignored", set(s["subagents"]) == {"a1", "a2"} and s["tasks"] == [])
st.apply_hook(s, {"hook_event_name": "SubagentStop", "agent_id": "a1",
                  "background_tasks": [{"id": "a1", "type": "subagent"}, {"id": "a2", "type": "subagent"}]}, 110.0)
check("own subagent stop", set(s["subagents"]) == {"a2"})
st.apply_hook(s, {"hook_event_name": "Stop", "permission_mode": "plan",
                  "background_tasks": [{"id": "b1", "type": "shell"}]}, 111.0)
check("stop → idle, lost subagent dropped, shell task kept",
      s["working"] is False and s["subagents"] == {} and s["tasks"] == [{"id": "b1", "type": "shell"}] and s["mode"] == "plan")

# ---- скрипт цілком ----
st_dir = tmp / "state" / "agents"
script = tmp / "aihome_cc" / "agent_status.py"; script.parent.mkdir(parents=True)
script.write_bytes(pathlib.Path(st.__file__).read_bytes())          # самостійний: працює без решти пакета
ENV = dict(os.environ, MOZOK_DATA=str(tmp))
def run(mode, key, payload):
    return subprocess.run([sys.executable, str(script), mode, key], input=json.dumps(payload).encode(), env=ENV,
                          capture_output=True, creationflags=NO_WINDOW)
r = run("status", "t1", STATUS)
check("script status prints line", r.returncode == 0 and r.stdout.decode("utf-8") == "Fable 5.2 · medium · 17%")
r = run("hook", "t1", {"hook_event_name": "UserPromptSubmit", "permission_mode": "acceptEdits"})
check("script hook is silent", r.returncode == 0 and r.stdout == b"" and r.stderr == b"")
d = json.loads((st_dir / "t1.json").read_text(encoding="utf-8"))
check("script merges both sources", d["model"]["name"] == "Fable 5.2" and d["working"] is True and d["mode"] == "acceptEdits")
check("limits file", json.loads((st_dir / "_limits.json").read_text(encoding="utf-8"))["source"] == "t1")
check("no lock left", not list(st_dir.glob("*.lock")) and not list(st_dir.glob("*.tmp")))
check("bad key refused", run("hook", "..\\x", {}).returncode == 2 and run("oops", "t1", {}).returncode == 2)
r = subprocess.run([sys.executable, str(script), "hook", "t1"], input=b"not json", env=ENV, capture_output=True, creationflags=NO_WINDOW)
check("garbage input does not fail the session", r.returncode == 0 and r.stdout == b"")
ps = [subprocess.Popen([sys.executable, str(script), "hook" if i % 2 else "status", "t2"], stdin=subprocess.PIPE, env=ENV,
                       stdout=subprocess.DEVNULL, creationflags=NO_WINDOW) for i in range(12)]
for i, p in enumerate(ps):
    p.communicate(json.dumps({"hook_event_name": "SubagentStart", "agent_id": f"a{i}"} if i % 2 else STATUS).encode())
d = json.loads((st_dir / "t2.json").read_text(encoding="utf-8"))
check("concurrent writers lose nothing", len(d["subagents"]) == 6 and d["model"]["name"] == "Fable 5.2")

# ---- файл налаштувань ----
path = ag.status_settings("t9", {"model": "opus", "enabledPlugins": {"x": True},
                                  "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "own"}]}]}}, tmp / "cfg")
cfg = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
check("settings keep base", cfg["model"] == "opus" and cfg["enabledPlugins"] == {"x": True})
check("settings status line", cfg["statusLine"]["command"].endswith("status t9") and "agent_status.py" in cfg["statusLine"]["command"])
check("settings hooks appended", len(cfg["hooks"]["Stop"]) == 2 and cfg["hooks"]["Stop"][0]["hooks"][0]["command"] == "own"
      and set(cfg["hooks"]) == set(st.EVENTS) | {"PreToolUse"} and cfg["hooks"]["SubagentStart"][0]["hooks"][0]["command"].endswith("hook t9"))

(tmp / "cfg" / "t9.json").write_text(json.dumps({"version": "2.1.334"})); old = json.loads(pathlib.Path(ag.status_settings("t9", {}, tmp / "cfg")).read_text(encoding="utf-8"))["hooks"]
(tmp / "cfg" / "t9.json").write_text(json.dumps({"version": "2.1.358"})); new = json.loads(pathlib.Path(ag.status_settings("t9", {}, tmp / "cfg")).read_text(encoding="utf-8"))["hooks"]
check("Interrupt only for a CLI that knows it", "Interrupt" not in old and "Interrupt" in new)
for ev in ("StopFailure", "Interrupt"):
    s = {"working": True, "attention": {"type": "permission_prompt"}}; st.apply_hook(s, {"hook_event_name": ev}, 5.0)
    check(f"{ev} ends the turn", s["working"] is False and s["attention"] is None)

# ---- реєстр ----
log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
reg = ag.AgentRegistry(log, 8798, tmp / "tabs.json", spawn_host=False, status_dir=st_dir)
reg._tabs = [{"id": "t1", "provider": "claude", "title": "К", "cwd": "C:\\", "session": "s1", "created": 1.0,
              "model": "opus", "effort": "", "mode": "plan"},
             {"id": "t5", "provider": "shell", "title": "П", "cwd": "C:\\", "session": "s5", "created": 1.0}]
ag._claude_exe = lambda: r"C:\x\claude.exe"
argv = reg._argv(reg._tabs[0], False)
check("argv options", argv[-4:] == ["--model", "opus", "--permission-mode", "plan"] and "--effort" not in argv
      and argv[argv.index("--settings") + 1].endswith("t1.settings.json"))
check("shell argv untouched", reg._argv(reg._tabs[1], False) == (["powershell.exe", "-NoLogo"] if os.name == "nt" else [login_shell(), "-l"]))
d = reg.describe()                                   # хоста немає: сесії не живі
me = d["sessions"][0]
check("describe: dead session is idle", me["status"]["working"] is False and me["status"]["model"]["name"] == "Fable 5.2"
      and me["model"] == "opus" and me["mode"] == "plan" and "status" not in d["sessions"][1])
check("describe: options", d["options"]["models"][0] == "fable" and "bypassPermissions" not in d["options"]["modes"])
L = d["limits"]["items"]
check("describe: limits ordered", [i["id"] for i in L] == ["five_hour", "seven_day", "seven_day_fable"]
      and L[0]["used"] == 45 and L[0]["expired"] is False and L[2]["expired"] is True)
live = reg._status("t1", True)
z = {}; st.apply_hook(z, {"hook_event_name": "SubagentStart", "agent_id": "a1"}, 1.0); st.apply_hook(z, {"hook_event_name": "Stop", "background_tasks": [{"id": "t9", "type": "subagent"}]}, 2.0)
check("a background subagent listed under another number is still one that works", set(z["subagents"]) == {"t9"})
check("live status", live["working"] is True and live["mode"] == "acceptEdits" and live["tasks"] == 0)
(st_dir / "t1.json").write_text(json.dumps({"model": {"id": "claude-sonnet-5-6", "name": "Sonnet 5.6"}, "effort": "low", "turns": 0}), encoding="utf-8")
fresh = reg._status("t1", True, reg._tabs[0])
check("before first turn: launch options win", fresh["model"] == {"id": "opus", "name": "Opus"} and fresh["mode"] == "plan" and fresh["effort"] == "low")
(st_dir / "t1.json").write_text(json.dumps({"model": {"id": "claude-sonnet-5-6", "name": "Sonnet 5.6"}, "mode": "auto", "turns": 2}), encoding="utf-8")
later = reg._status("t1", True, reg._tabs[0])
check("after a turn: what the CLI reports wins", later["model"]["name"] == "Sonnet 5.6" and later["mode"] == "auto")
for bad in (dict(model="gpt"), dict(effort="extreme"), dict(mode="bypassPermissions")):
    try: reg.set_options("t1", **bad); check("bad option refused", False)
    except ag.AgentError: check("bad option refused", True)
try: reg.set_options("t5", model="opus"); check("options only for claude", False)
except ag.AgentError: check("options only for claude", True)
check("no change → nothing", reg.set_options("t1", model="opus", mode="plan") == [])
check("dead session: saved for next launch", reg.set_options("t1", model="sonnet", effort="high", mode="auto")
      == ["model:later", "effort:later", "mode:later"] and reg._tabs[0]["model"] == "sonnet"
      and json.loads((tmp / "tabs.json").read_text(encoding="utf-8"))[0]["effort"] == "high")
try: reg.open("claude", model="nope"); check("open validates", False)
except ag.AgentError: check("open validates", True)
empty = ag.AgentRegistry(log, 8798, tmp / "tabs2.json", spawn_host=False, status_dir=tmp / "none")
check("no data → limits None", empty.describe()["limits"] is None)
print(f"{ok} ok, {fail} fail")

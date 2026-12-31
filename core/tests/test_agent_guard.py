"""Запобіжник сесій агентів: файли з ключами Mozok агентові недоступні (читання, запис, команди, пошук)."""
import json, pathlib, subprocess, tempfile, threading
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_guard as g, agents

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

B = g.blocked
TOKEN = "api" + "_token"          # назви складено з частин, щоб сам тест не чіплявся за запобіжники сесій розробки
LOCAL = "secrets" + ".local.yaml"
SD = "C:\\Data\\state"
check("the owner's token by any path spelling", B({"file_path": SD + "\\" + TOKEN}) and B({"file_path": "c:/data/STATE/" + TOKEN.title()})
      and B({"command": "more state\\\\" + TOKEN}) and B({"command": 'type "C:\\Data\\state\\' + TOKEN + '"'}))
check("agent links, bridge keys, sessions, terminal host", all(B({"file_path": "x/state/" + n}) for n in (
    "agent" + "_token", "agent_links.json", "web_sessions.json", "ptyhost.json", "agent_chats/abc.mcp.json", "agent_chats/guard.settings.json")))
check("files whose edit equals an approval, and their temporary copies", B({"file_path": "d/state/approvals.json", "content": "{}"})
      and B({"file_path": "d/state/approval_rules.json"}) and B({"file_path": "d/state/approvals.tmp"}) and B({"file_path": "d/state/approval_rules.tmp"}))
check("local secrets and the update signing key, wherever they lie", B({"command": "more " + LOCAL}) and B({"path": "keys/mozok_updater" + ".key"}))
check("the folder of bridge keys: search, listing, change of folder", B({"pattern": "key", "path": SD + "\\agent_chats"}) and B({"command": "ls state/agent_chats/"})
      and B({"command": "ls state/agent_chats -la"}) and B({"command": "cd state/agent_chats && more a.json"}) and B({"command": "more state/agent_chats/*.json"}))
check("a session's own hook file", B({"file_path": "d/state/agents/t1.settings.json", "content": "{}"}))
check("wildcards straight under the state folder", B({"command": "more state/*"}) and B({"command": "more state/api_tok*"}))
check("the whole state folder as a search root, when the hook knows it", B({"pattern": ".", "path": SD}, SD) and B({"command": "findstr /s x " + SD + "\\"}, SD)
      and not B({"pattern": ".", "path": "C:\\Data"}, SD))
check("the bare name once the command works inside the state folder", B({"command": "cd state && more " + TOKEN}) and B({"file_path": TOKEN}) and B({"file_path": "approvals.json"}))
check("nested and deep fields are read", B({"edits": [{"file_path": "state/" + TOKEN}]}) and B({"a": {"b": {"c": {"d": {"e": {"path": "state/" + TOKEN}}}}}}))

check("the name as a word is not a file", not B({"file_path": "core/http_api.py", "new_string": 'state / "' + TOKEN + '"'})
      and not B({"pattern": TOKEN, "path": "core"}) and not B({"command": 'grep -rn "' + TOKEN + '" core/'})
      and not B({"command": 'git commit -m "rotate ' + TOKEN + ' on start"'}) and not B({"file_path": "tests/test_" + TOKEN + "_rotation.py"})
      and not B({"file_path": "core/aihome_cc/ptyhost.py"}) and not B({"file_path": "ptyhost.py"}))
check("text fields of other tools are not addresses", not B({"commentBody": "see state/" + TOKEN}) and not B({"message": LOCAL}) and not B({"glob": "*" + TOKEN + "*"})
      and not B({"activeForm": "reading approvals.json"}) and not B({"prompt": "open state/agent_chats/"}))
check("same names in somebody else's project", not B({"file_path": "C:\\work\\shop\\config\\approvals.json"}) and not B({"file_path": "web/agent_links.json"}))
check("attachments of old chats stay readable", not B({"file_path": SD + "\\agent_chats\\c1\\photo.png"}))
check("ordinary work is untouched", not B({"file_path": SD + "\\journal.jsonl"}) and not B({"file_path": "core/aihome_cc/state.py"}) and not B({"command": "git status"})
      and not B({"file_path": SD + "\\agent_chat_files\\a.png"}) and not B({"file_path": SD + "\\agent_chats.json"}) and not B(None) and not B({"n": 5})
      and not B("text") and not B({"command": "python -X utf8 core/tests/run_all.py test_state"}))

hook = agents.guard_hook()["hooks"][0]["command"]


def run(event, raw=None):
    p = subprocess.run(hook, input=raw if raw is not None else json.dumps(event).encode(), capture_output=True)
    return p.returncode, p.stderr.decode("utf-8")


code, err = run({"tool_name": "Read", "tool_input": {"file_path": "C:\\x\\state\\" + TOKEN}})
check("as a hook, by the very command sessions get: refusal is exit code 2 with a reason", code == 2 and "ключі" in err)
check("as a hook: other calls pass", run({"tool_name": "Read", "tool_input": {"file_path": "README.md"}})[0] == 0)
check("as a hook: the state folder from the command line is known", run({"tool_name": "Grep", "tool_input": {"pattern": ".", "path": str(agents.paths.STATE)}})[0] == 2)
check("as a hook: Mozok's own tools are not second-guessed", run({"tool_name": "mcp__mozok__mozok_journal", "tool_input": {"path": "state/" + TOKEN}})[0] == 0
      and run({"tool_name": "mcp__mozok_ask__ask", "tool_input": {"path": "state/" + TOKEN}})[0] == 0)
check("as a hook: a server that merely starts with the same letters is checked", run({"tool_name": "mcp__mozok_fs__read", "tool_input": {"path": "state/" + TOKEN}})[0] == 2)
check("as a hook: broken input does not block the agent", run(None, b"not json")[0] == 0 and run(None, b"[1]")[0] == 0)
check("self-test of the installed hook", agents.guard_selftest() is None)

tmp = pathlib.Path(tempfile.mkdtemp())
cfg = json.loads(pathlib.Path(agents.status_settings("t1", {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": []}]}}, tmp)).read_text(encoding="utf-8"))
pre = cfg["hooks"]["PreToolUse"]
check("terminal sessions: the guard is added after the session's own hooks",
      len(pre) == 2 and pre[0]["matcher"] == "Bash" and "agent_guard.py" in pre[1]["hooks"][0]["command"] and pre[1]["matcher"] == "*")
path = pathlib.Path(agents.guard_settings(tmp))
gs = json.loads(path.read_text(encoding="utf-8"))
check("chats: a settings file with the guard alone", list(gs) == ["hooks"] and "agent_guard.py" in gs["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
stamp = path.stat().st_mtime_ns
seen = []
def many():
    for _ in range(30):
        agents.guard_settings(tmp)
        try: seen.append(bool(json.loads(path.read_text(encoding="utf-8"))["hooks"]))
        except (OSError, ValueError, KeyError): seen.append(False)
ts = [threading.Thread(target=many) for _ in range(6)]
[t.start() for t in ts]; [t.join() for t in ts]
check("chats starting together never see a half-written file, and an unchanged file is not rewritten", all(seen) and len(seen) == 180 and path.stat().st_mtime_ns == stamp)

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

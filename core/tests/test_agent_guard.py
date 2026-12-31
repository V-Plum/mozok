"""Запобіжник сесій агентів: файли з ключами Mozok агентові недоступні (читання, запис, команди, пошук)."""
import json, os, pathlib, subprocess, tempfile, threading
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_guard as g, agents
from aihome_cc.os_process import command_line as cl

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

TOKEN = "api" + "_token"          # назви складено з частин, щоб сам тест не чіплявся за запобіжники сесій розробки
LOCAL = "secrets" + ".local.yaml"
g.POSIX = False                    # тут написання Windows на будь-якій системі; Linux — у test_agent_guard_wild
HOME, SD = "C:\\Home", "C:\\Home\\data\\state"


def B(inp, cwd=HOME, tool=""):
    return g.blocked(inp, SD, cwd, tool)


def cmd(text, cwd=HOME):
    return B({"command": text}, cwd)


check("the owner's token by any path spelling", B({"file_path": SD + "\\" + TOKEN}) and B({"file_path": "c:/home/DATA/State/" + TOKEN.title()})
      and B({"file_path": "data\\state\\" + TOKEN}) and B({"file_path": "/c/Home/data/state/" + TOKEN}) and B({"file_path": "data/x/../state/./" + TOKEN})
      and cmd("more data\\\\state\\\\" + TOKEN) and cmd('type "' + SD + "\\" + TOKEN + '"'))
check("spellings Windows reads as the same file", B({"file_path": SD + "\\" + TOKEN + "."}) and B({"file_path": SD + "\\" + TOKEN + "::$DATA"})
      and B({"file_path": SD + "\\.\\" + TOKEN}))
check("agent links, bridge keys, sessions, terminal host", all(B({"file_path": SD + "/" + n}) for n in (
    "agent" + "_token", "agent_links.json", "web_sessions.json", "web_access.json", "ptyhost.json", "agent_chats/abc.mcp.json", "agent_chats/guard.settings.json")))
check("files whose edit equals an approval, and their temporary copies", B({"file_path": SD + "/approvals.json", "content": "{}"})
      and B({"file_path": SD + "/approval_rules.json"}) and B({"file_path": SD + "/approvals.tmp"}) and B({"file_path": SD + "/approval_rules.tmp"}))
check("errands and chats carry standing permissions: closed, with their temporary and broken copies", all(B({"file_path": SD + "/" + n}, tool="Edit") for n in (
    "errands.json", "errands.tmp", "errands.20261231-120000.bad", "agent_chats.json", "agent_chats.tmp")) and cmd("more data/state/errands.json"))
check("local secrets and the update signing key, wherever they lie", cmd("more " + LOCAL) and B({"path": "keys/mozok_updater" + ".key"}) and cmd("more data/secrets.loc*"))
check("the folder of bridge keys: search, listing, change of folder", B({"pattern": "key", "path": SD + "\\agent_chats"}) and cmd("ls data/state/agent_chats/")
      and cmd("ls data/state/agent_chats -la") and cmd("cd data/state/agent_chats && more a.json") and cmd("more data/state/agent_chats/*.json"))
check("a session's own hook file, and the guard itself for writing tools", B({"file_path": SD + "/agents/t1.settings.json", "content": "{}"})
      and B({"file_path": g.__file__, "content": ""}, tool="Write") and not B({"file_path": g.__file__}, tool="Read"))
check("wildcards that would reach a key", cmd("more data/state/*") and cmd("more data/state/api_tok*") and cmd("more data/sta?e/" + TOKEN)
      and cmd("more */state/" + TOKEN) and cmd("more data/state/{" + TOKEN + ",x}") and cmd("more *", SD))
check("the whole state folder as a target, absolute or relative", B({"pattern": ".", "path": SD}) and B({"pattern": ".", "path": "data/state"})
      and cmd("findstr /s x " + SD + "\\") and cmd("tar czf x.tgz data/state") and cmd("cp -r data/state D:/tmp/x"))
check("a file pattern next to the search folder", B({"pattern": ".", "path": "C:/Home/data", "glob": "state/" + TOKEN}) and B({"pattern": ".", "glob": "data/state/*"})
      and B({"pattern": ".", "path": "C:/Home/data", "glob": "**/" + TOKEN + "*"}) and not B({"pattern": TOKEN, "path": "core", "glob": "*.py"}))
check("the bare name once the command or the session works inside the state folder", cmd("cd data/state && more " + TOKEN) and cmd("pushd " + SD + "; type " + TOKEN)
      and cmd("Set-Location data\\state; Get-Content approvals.json") and B({"file_path": TOKEN}, cwd=SD) and cmd("more " + TOKEN, SD))
check("nested and deep fields are read", B({"edits": [{"file_path": SD + "/" + TOKEN}]}) and B({"a": {"b": {"c": {"d": {"e": {"path": SD + "/" + TOKEN}}}}}}))

check("the name as a word is not a file", not B({"file_path": "core/http_api.py", "new_string": 'state / "' + TOKEN + '"'})
      and not B({"pattern": TOKEN, "path": "core"}) and not cmd('grep -rn "' + TOKEN + '" core/') and not cmd('grep -n "' + TOKEN + '" core/aihome_cc/state.py')
      and not cmd('git commit -m "AH-1 state: rotate ' + TOKEN + '"') and not cmd("grep -rn approvals core/ | grep -v state")
      and not cmd("rg -n ptyhost core/aihome_cc/state.py") and not cmd("git add core/aihome_cc/state.py && git commit -m approvals")
      and not B({"file_path": "tests/test_" + TOKEN + "_rotation.py"}) and not B({"file_path": "core/aihome_cc/ptyhost.py"}) and not B({"file_path": TOKEN}))
check("other folders named state are nobody's business", not cmd("ls C:/Home/.claude/state/*.md") and not cmd("npx eslint src/state/*.ts")
      and not B({"file_path": "C:\\work\\shop\\state\\approvals.json"}) and not B({"file_path": "web/state/agent_links.json"}) and not B({"pattern": ".", "path": "src/state"}))
check("text fields of other tools are not addresses", not B({"commentBody": "see " + SD + "/" + TOKEN}) and not B({"message": LOCAL})
      and not B({"activeForm": "reading approvals.json"}) and not B({"prompt": "open data/state/agent_chats/"}))
check("attachments of old chats stay readable", not B({"file_path": SD + "\\agent_chats\\c1\\photo.png"}))
check("ordinary work is untouched", not B({"file_path": SD + "\\journal.jsonl"}) and not B({"file_path": "core/aihome_cc/state.py"}) and not cmd("git status")
      and not B({"file_path": SD + "\\agent_chat_files\\a.png"}) and not B(None) and not B({"n": 5})
      and not B("text") and not cmd("python -X utf8 core/tests/run_all.py test_state") and not cmd("cd core && ls") and not cmd("dir /d C:\\Home"))
check("without the state folder only the names that are keys anywhere still count", g.blocked({"file_path": "x/" + LOCAL}) and not g.blocked({"file_path": SD + "/" + TOKEN}))

hook = agents.guard_hook()["hooks"][0]["command"]
REAL = str(agents.paths.STATE)


def run(event, raw=None):
    p = subprocess.run(cl(hook), input=raw if raw is not None else json.dumps(event).encode(), capture_output=True)
    return p.returncode, p.stderr.decode("utf-8")


code, err = run({"tool_name": "Read", "tool_input": {"file_path": REAL + "\\" + TOKEN}})
check("as a hook, by the very command sessions get: refusal is exit code 2 with a reason", code == 2 and "ключі" in err)
check("as a hook: other calls pass", run({"tool_name": "Read", "tool_input": {"file_path": "README.md"}})[0] == 0)
check("as a hook: paths count from the session's folder", run({"tool_name": "Bash", "cwd": REAL, "tool_input": {"command": "more " + TOKEN}})[0] == 2
      and run({"tool_name": "Bash", "cwd": str(pathlib.Path(REAL).parent), "tool_input": {"command": "more " + TOKEN}})[0] == 0)
check("as a hook: Mozok's own tools are not second-guessed", run({"tool_name": "mcp__mozok__mozok_journal", "tool_input": {"path": REAL + "/" + TOKEN}})[0] == 0
      and run({"tool_name": "mcp__mozok_ask__ask", "tool_input": {"path": REAL + "/" + TOKEN}})[0] == 0)
check("as a hook: a server that merely starts with the same letters is checked", run({"tool_name": "mcp__mozok_fs__read", "tool_input": {"path": REAL + "/" + TOKEN}})[0] == 2)
check("as a hook: broken input does not block the agent", run(None, b"not json")[0] == 0 and run(None, b"[1]")[0] == 0)
check("self-test of the installed hook", agents.guard_selftest() is None)

tmp = pathlib.Path(tempfile.mkdtemp())
cfg = json.loads(pathlib.Path(agents.status_settings("t1", {"model": "opus", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": []}]}}, tmp)).read_text(encoding="utf-8"))
pre = cfg["hooks"]["PreToolUse"]
check("terminal sessions and Jarvis: the guard is added after the session's own hooks, its settings kept",
      len(pre) == 2 and pre[0]["matcher"] == "Bash" and "agent_guard.py" in pre[1]["hooks"][0]["command"] and pre[1]["matcher"] == "*" and cfg["model"] == "opus")
path = pathlib.Path(agents.guard_settings(tmp))
gs = json.loads(path.read_text(encoding="utf-8"))
check("chats: a settings file with the guard alone", set(gs) == {"hooks", "disableAllHooks"} and "agent_guard.py" in gs["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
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
path.write_text("{}", encoding="utf-8")
with open(path, "rb"):               # файл тримає запущений CLI: заміна не вдається, розмова однаково стартує
    check("a settings file that cannot be replaced right now does not stop a chat from starting", agents.guard_settings(tmp) == str(path))

# ---- доручення (AH-244): правки лише у своїй теці, до Mozok лише через його інструменти ----
work = tmp / "errand work"
(work / "sub").mkdir(parents=True); (tmp / "other").mkdir()
E = lambda tool, **inp: g.errand_refusal(tool, inp, str(work))
check("errand: edits inside its folder pass", all(E(t, file_path=str(work / "sub" / "a.txt")) is None for t in ("Write", "Edit", "MultiEdit"))
      and E("NotebookEdit", notebook_path=str(work / "n.ipynb")) is None and E("Write", file_path=os.path.join("sub", "b.txt")) is None)
check("errand: edits outside are refused, whatever the spelling", all(E("Edit", file_path=p) for p in (
    str(tmp / "other" / "a.txt"), str(work / ".." / "other" / "a.txt"), str(work) + "2" + os.sep + "a.txt", "\\\\server\\share\\a.yaml" if os.name == "nt" else "/mnt/share/a.yaml", os.path.join("..", "a.txt"), ""))
      and E("Write") and E("MultiEdit", file_path=5))
try:
    import _winapi
    _winapi.CreateJunction(str(tmp / "other"), str(work / "door"))
    check("errand: a link inside the folder that leads out of it is outside", bool(E("Write", file_path=str(work / "door" / "a.txt"))))
except (ImportError, OSError, AttributeError):
    print("junctions are not available here: that check is skipped")
check("errand: reading is not limited to the folder", E("Read", file_path=str(tmp / "other" / "a.txt")) is None and E("Grep", path=str(tmp)) is None)
check("errand: Mozok is reached only through its own tools", all(E("Bash", command=c) for c in (
    "python core/mcp_server.py", "python -m aihome_cc.mcp_bridge", "curl http://127.0.0.1:8787/api/agent/call", "curl localhost:8788/mcp",
    "mozok.exe  mcp", "$env:MOZOK_CHAT=''; x", "curl http://localhost/api/agent/call", "curl http://127.0.0.1:8791/info")) and bool(E("PowerShell", command="irm http://127.0.0.1:8787/api/v1/state")))
check("errand: ordinary commands pass", all(E("Bash", command=c) is None for c in ("git status", "python tools/report.py --port 18787", "ls C:/Home",
      "python core/tests/run_all.py test_mcp_http", "curl https://cam.example/api/v1/events", "python -m pytest tests/test_agent_gateway.py")))
for bad in (".claude/settings.local.json", ".CLAUDE/skills/x/SKILL.md", "sub/.git/hooks/pre-commit", ".mcp.json", ".vscode/tasks.json",
            ".git./config", ".codex/config.toml", "a/../.claude/agents/x.md"):
    check(f"errand: no edits of files the CLI, the editor or git run by themselves ({bad})", E("Write", file_path=str(work / bad)) == g.ERRAND_SETUP)
inner = work / ".claude" / "worktrees" / "job"; inner.mkdir(parents=True)
check("errand: a folder that itself lies under .claude is still its own to edit", g.errand_refusal("Write", {"file_path": str(inner / "notes.md")}, str(inner)) is None
      and g.errand_refusal("Write", {"file_path": str(inner / ".git" / "config")}, str(inner)) == g.ERRAND_SETUP)
check("errand: every named path is checked, not only the first", E("NotebookEdit", file_path=str(work / "a.ipynb"), notebook_path=str(work / ".claude" / "x.ipynb")) == g.ERRAND_SETUP
      and E("NotebookEdit", notebook_path=str(work / ".vscode" / "x.ipynb")) == g.ERRAND_SETUP)
for fine in ("notes/claude.md", "src/git.py", "mcp.json.txt", ".gitignore", ".github/workflows/ci.yml"):
    check(f"errand: an ordinary file with a similar name is still editable ({fine})", E("Write", file_path=str(work / fine)) is None)
check("errand: a folder that cannot be made out means no edits at all", bool(g.errand_refusal("Edit", {"file_path": str(work / "a.txt")}, "")))
odd = tmp / "odd $HOME %TEMP% `x`"; odd.mkdir()
ohook = agents.guard_hook(str(odd))["hooks"][0]["command"]
check("errand: the folder travels encoded, so no shell can change it", str(odd) not in ohook and "$HOME" not in ohook and "\\\\nas" not in agents.guard_hook("\\\\nas\\share\\p")["hooks"][0]["command"]
      and subprocess.run(cl(ohook), input=json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(odd / "a.txt")}}).encode(), capture_output=True).returncode == 0
      and subprocess.run(cl(ohook), input=json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(work / "a.txt")}}).encode(), capture_output=True).returncode == 2
      and subprocess.run(cl(ohook.rsplit(" ", 1)[0] + " '!!!'"), input=json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(odd / "a.txt")}}).encode(), capture_output=True).returncode == 2)
ehook = agents.guard_hook(str(work) + os.sep)["hooks"][0]["command"]
def erun(event):
    p = subprocess.run(cl(ehook), input=json.dumps(event).encode(), capture_output=True)
    return p.returncode, p.stderr.decode("utf-8")
out_e = erun({"tool_name": "Edit", "cwd": str(work), "tool_input": {"file_path": str(tmp / "other" / "a.txt")}})
check("errand, as a hook: a folder with a space and a trailing slash still arrives whole; the refusal names the folder",
      out_e[0] == 2 and str(work) in out_e[1] and out_e[1].startswith(g.ERRAND_MARK) and g.ERRAND_DOOR.startswith(g.ERRAND_MARK) and erun({"tool_name": "Edit", "cwd": str(work), "tool_input": {"file_path": str(work / "a.txt")}})[0] == 0)
check("errand, as a hook: the key guard still works", erun({"tool_name": "Read", "tool_input": {"file_path": REAL + "/" + TOKEN}})[0] == 2)
check("an ordinary conversation's hook knows nothing of folders", run({"tool_name": "Edit", "tool_input": {"file_path": str(tmp / "other" / "a.txt")}})[0] == 0)
pe, pe2 = pathlib.Path(agents.guard_settings(tmp, str(work))), pathlib.Path(agents.guard_settings(tmp, str(tmp / "other")))
check("errand settings make every shell command ask, whatever the user allowed beforehand; a plain chat is left alone",
      json.loads(pe.read_text(encoding="utf-8"))["permissions"] == {"ask": list(agents.ERRAND_ASK)}
      and "permissions" not in json.loads(pathlib.Path(agents.guard_settings(tmp)).read_text(encoding="utf-8"))
      and json.loads(pathlib.Path(agents.guard_settings(tmp, str(work), str(tmp / "undo"), "c1")).read_text(encoding="utf-8"))["permissions"]["ask"][0] == "Bash"
      and "permissions" not in json.loads(pathlib.Path(agents.guard_settings(tmp, None, str(tmp / "undo"), "c1")).read_text(encoding="utf-8")))
check("errands: each folder has its own settings file, the ordinary one is untouched", pe != pe2 and pe != path and pe.parent == tmp
      and "--errand" in pe.read_text(encoding="utf-8") and "--errand" not in pathlib.Path(agents.guard_settings(tmp)).read_text(encoding="utf-8"))
check("errands: those files are themselves out of an agent's reach", g.blocked({"file_path": str(agents.paths.STATE / "agent_chats" / pe.name)}, str(agents.paths.STATE)))

# AH-296: у дорученні все, чого немає в переліку безпечних, питає
def eout(event, raw=None):
    p = subprocess.run(cl(ehook), input=raw if raw is not None else json.dumps(event).encode(), capture_output=True)
    return p.returncode, (json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"] if p.stdout.strip() else None)
check("errand: shell, web, skills, foreign MCP servers and tools not invented yet ask", all(eout({"tool_name": n, "tool_input": {}}) == (0, "ask") for n in ("Bash", "Monitor", "WebFetch", "Skill", "mcp__jira__search", "FutureTool")))
check("errand: reading, searching, its own files and Mozok's tools do not", all(eout({"tool_name": n, "tool_input": {"file_path": str(work / "a.txt")}}) == (0, None) for n in ("Read", "Grep", "Edit", "Agent", "mcp__mozok__mozok_state")))
check("errand: a call that cannot be made out is refused", eout(None, b"{oops")[0] == 2 and eout(None, b"[]")[0] == 2 and eout({"tool_input": {}})[0] == 2)
check("an ordinary chat gets no such answer", run({"tool_name": "WebFetch", "tool_input": {}})[0] == 0 and not subprocess.run(cl(hook), input=b'{"tool_name": "WebFetch"}', capture_output=True).stdout)

check("errand: a crash of the hook is a refusal, in an ordinary chat it is not", eout(None, b"[" * 200000)[0] == 2 and eout(None, b'{"tool_name":"X","tool_input":' + b"[" * 200000)[0] == 2)
from aihome_cc import skills
st = tmp / "st"; kit = st / "agent_kit" / "mozok" / "skills" / "safety"; kit.mkdir(parents=True)
(kit / "SKILL.md").write_bytes((skills.SHIPPED / "safety" / "SKILL.md").read_bytes())
sk = lambda n: g.errand_asks("Skill", {"skill": n}, str(st))      # noqa: E731
check("errand: Mozok's own unchanged skill opens without a card, any other asks", not sk("mozok:safety") and sk("mozok:network") and sk("safety") and sk("other:safety") and sk("mozok:../x") and sk(None))
(kit / "SKILL.md").write_text("---\ndescription: x\n---\n!`whoami`", encoding="utf-8")
check("errand: …and an altered one asks", sk("mozok:safety"))
check("errand: every shipped skill is plain text, with neither commands nor tool grants", all("allowed-tools" not in (x := f.read_text(encoding="utf-8")) and "!`" not in x and "```!" not in x for f in skills.SHIPPED.rglob("SKILL.md")))
check("errand: a subagent that runs elsewhere asks, one here does not", g.errand_asks("Agent", {"isolation": "remote"}) and not g.errand_asks("Agent", {"isolation": "worktree"}) and not g.errand_asks("Task", {}))
check("a profile waiting for the restart and the journal of changes are closed to agents", all(g.blocked({"file_path": str(agents.paths.STATE / n)}, str(agents.paths.STATE)) for n in ("profile_import.json", "profile_secrets.yaml", "profile_import.tries", "ha_changes.jsonl")))
check("errand: the hook gets more time than usual", agents.guard_hook(str(work))["hooks"][0]["timeout"] > agents.guard_hook()["hooks"][0]["timeout"])

here = pathlib.Path(g.__file__)
check("neither guard can be rewritten by an agent, both can be read", all(B({"file_path": str(here.with_name(n)), "content": ""}, tool="Write") and not B({"file_path": str(here.with_name(n))}, tool="Read") for n in ("agent_guard.py", "codex_guard.py")))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

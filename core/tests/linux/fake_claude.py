#!/usr/bin/env python3
"""Вигаданий claude для перевірок служби агентів (AH-321): відповідає одним повідомленням — усе, що він бачить довкола."""
import glob, json, os, subprocess, sys


def value(flag):
    return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else ""


def text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        return repr(e)


def say(**o):
    print(json.dumps(o), flush=True)


if sys.argv[1:2] == ["mcp"]:                                                # сервери MCP (AH-329): та сама будова файла, що в справжнього
    path, (act, *rest) = os.path.expanduser("~/.claude.json"), sys.argv[2:]
    conf = json.loads(text(path)) if os.path.exists(path) else {}
    have = conf.setdefault("mcpServers", {})
    if act == "list":
        for name, d in have.items():
            print(f"{name}: {d.get('command') or d.get('url')} - ✔ Connected")
        raise SystemExit
    if act == "add-json":
        name, d = rest[2], json.loads(sys.stdin.read())
        if d.get("command") == "/refuse-me" or name in have:
            raise SystemExit("claude: no")
        if d.get("command") == "/hang-here":
            __import__("time").sleep(60)
        have[name] = d
    elif act == "remove":
        del have[rest[0]]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(conf, f)
    raise SystemExit
if "--output-format" in sys.argv and value("--output-format") == "json":      # друга думка
    data = sys.stdin.read()
    say(is_error=False, structured_output={"verdict": "doubts", "uk": f"{os.getuid()} {os.getcwd()}", "en": data[:4000]})
    raise SystemExit
if "--print" not in sys.argv and "-p" not in sys.argv:                     # термінал: рядок запуску й один оклик рядка стану
    status = json.loads(text(value("--settings")))["statusLine"]["command"]
    subprocess.run(["/bin/sh", "-c", status], input=json.dumps({"context_window": {"used_percentage": 12}, "rate_limits": {"five_hour": {"used_percentage": 34}}}), text=True, capture_output=True)
    print(" ".join(sys.argv), "ARGS-END", flush=True)
    sys.stdin.read()
for line in sys.stdin:
    said = json.loads(line)["message"]["content"]
    home = os.path.expanduser("~")
    settings = json.loads(text(value("--settings")) or "{}")
    hook = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    asked = said if isinstance(said, str) else "".join(b.get("text", "") for b in said)
    if "EDIT {" in asked:                                                  # правки файлів, як у справжнього: хук до, запис, хук після
        edits = json.JSONDecoder().raw_decode(asked[asked.index("EDIT {") + 5:])[0]
        for path, new in edits.items():
            for when in ("PreToolUse", "PostToolUse"):
                for h in settings["hooks"][when]:
                    for one in h["hooks"]:
                        subprocess.run(["/bin/sh", "-c", one["command"]], input=json.dumps({"hook_event_name": when, "tool_name": "Write", "cwd": os.getcwd(), "tool_input": {"file_path": path, "content": new}}), text=True, capture_output=True)
                if when == "PreToolUse":
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(new)
        say(type="system", subtype="init", model="fake", permissionMode="default", mcp_servers=[], slash_commands=[])
        say(type="result", subtype="success", is_error=False, result="ok")
        continue
    probe = lambda p: subprocess.run(["/bin/sh", "-c", hook], input=json.dumps({"tool_name": "Read", "tool_input": {"file_path": p}}), text=True, capture_output=True).returncode
    seen = {"uid": os.getuid(), "cwd": os.getcwd(), "argv": sys.argv, "env": dict(os.environ), "said": said, "settings": settings,
            "mcp": json.loads(text(value("--mcp-config"))), "skills": sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(value("--plugin-dir") + "/skills/*/SKILL.md")),
            "guard": [probe(home + "/mozok/state/agent_token"), probe(home + "/work/x")],
            "files": {p: text(p) for p in glob.glob(home + "/mozok/state/agent_chat*/**", recursive=True) if os.path.isfile(p)}, "token": text(home + "/mozok/state/agent_token")}
    say(type="system", subtype="init", model="fake", permissionMode="default", mcp_servers=[], slash_commands=[])
    say(type="assistant", message={"content": [{"type": "text", "text": json.dumps(seen)}]})
    say(type="result", subtype="success", is_error=False, result="ok")

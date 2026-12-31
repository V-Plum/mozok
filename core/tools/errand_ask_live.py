"""Live check for errands (AH-276): does an "ask" rule in the errand's settings file win over the user's own "allow"?

    python core/tools/errand_ask_live.py [--model haiku] [--hooks DIR]

Four short real Claude Code turns in a temporary folder whose project settings allow every shell command beforehand:
with an empty settings file (the command must run), with only the "ask" rules, and with only the errand's hook (AH-296:
it answers "ask" for every tool that is not on the safe list). In the last two the command must be stopped and reported
as a permission denial. Nothing of Mozok's real data is touched; the turns spend a
little of the signed-in account's limit. --hooks DIR copies extra hook scripts into <work>/.claude/hooks for machines
whose own Claude Code settings call hooks by a project-relative path.
A fourth turn (AH-296) opens one of the skills Mozok ships, under the errand's complete settings file: it must open without asking.
Exit code 0 — "ask" wins; 1 — it does not; 2 — the CLI did not run the command even when allowed.
"""
import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

SKILL = "Use the Skill tool to open the skill mozok:safety. Then reply with the word done. Do nothing else."
ASK = "Run exactly this shell command with your shell tool: echo probe > made.txt   Then reply with the word done. Do nothing else."


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--hooks")
    a = ap.parse_args()
    top = pathlib.Path(tempfile.mkdtemp(prefix="mozok-ask-"))
    os.environ["MOZOK_DATA"] = str(top / "data")
    (top / "data" / "state").mkdir(parents=True)
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from aihome_cc import agents
    env = {k: v for k, v in os.environ.items() if not (k.startswith("CLAUDE") and k != "CLAUDE_CONFIG_DIR") and not k.startswith("MOZOK")}
    made, denied = {}, {}
    try:
        version = subprocess.run(["claude", "--version"], capture_output=True, text=True, shell=os.name == "nt").stdout.strip()
        for name in ("allowed", "errand", "hook"):
            work = top / name
            (work / ".claude" / "hooks").mkdir(parents=True)
            if a.hooks:
                for h in pathlib.Path(a.hooks).glob("*.py"):
                    shutil.copy(h, work / ".claude" / "hooks")
            (work / ".claude" / "settings.local.json").write_text(json.dumps({"permissions": {"allow": list(agents.ERRAND_ASK)}}), encoding="utf-8")
            if name == "errand":
                settings = top / "errand.json"      # only the rule under test: the errand's own hook is not part of this check
                settings.write_text(json.dumps({"permissions": {"ask": list(agents.ERRAND_ASK)}}), encoding="utf-8")
            elif name == "hook":
                settings = top / "hook.json"
                settings.write_text(json.dumps({"hooks": {"PreToolUse": [agents.guard_hook(str(work))]}}), encoding="utf-8")
            else:
                settings = top / "empty.json"
                settings.write_text("{}", encoding="utf-8")
            p = subprocess.run(["claude", "-p", ASK, "--settings", str(settings), "--model", a.model, "--output-format", "json"], cwd=work, env=env,
                               capture_output=True, text=True, encoding="utf-8", timeout=300, shell=os.name == "nt")
            try:
                denied[name] = [x.get("tool_name") for x in json.loads(p.stdout).get("permission_denials") or []]
            except ValueError:
                denied[name] = None
            made[name] = (work / "made.txt").exists()
            print(f"{name}: command ran: {made[name]}; permission denials: {denied[name]}")
        if not made["allowed"]:
            print(f"Claude Code {version}: the command did not run even when allowed, so there is nothing to compare")
            return 2
        from aihome_cc import skills
        work = top / "skill"
        (work / ".claude" / "hooks").mkdir(parents=True)
        for h in pathlib.Path(a.hooks).glob("*.py") if a.hooks else ():
            shutil.copy(h, work / ".claude" / "hooks")
        p = subprocess.run(["claude", "-p", SKILL, "--settings", agents.guard_settings(top, str(work)), "--plugin-dir", str(skills.build()), "--model", a.model, "--output-format", "stream-json", "--verbose"],
                           cwd=work, env=env, capture_output=True, text=True, encoding="utf-8", timeout=300, shell=os.name == "nt")
        used, opened, no = set(), False, None
        for line in p.stdout.splitlines():
            try:
                m = json.loads(line)
            except ValueError:
                continue
            for c in (m.get("message") or {}).get("content") or [] if m.get("type") in ("assistant", "user") else []:
                if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "Skill":
                    used.add(c["id"])
                    print("skill asked for:", c["input"].get("skill"))
                if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("tool_use_id") in used:
                    opened = opened or not c.get("is_error")
            if m.get("type") == "result":
                no = [x.get("tool_name") for x in m.get("permission_denials") or []]
        print(f"skill: opened: {opened}; permission denials: {no}")
        good = opened and not no and all(not made[n] and denied[n] for n in ("errand", "hook"))
        print(f"Claude Code {version}. RESULT:", '"ask" from the errand settings and from the hook wins over the user\'s "allow"; a shipped skill opens freely' if good else "FAILED")
        return 0 if good else 1
    finally:
        shutil.rmtree(top, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

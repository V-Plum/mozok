"""Live check of turn undo (AH-225, AH-288): one real Claude Code turn with Mozok's two hooks, then the undo.

    python core/tools/undo_live.py [--model haiku] [--hooks DIR] [--keep]

Everything happens in a temporary folder with its own Mozok state: the real data folder and the real conversations
are not touched. The turn is a real one under the signed-in Claude Code account, so it spends a little of its limit.
--hooks DIR copies extra hook scripts into <work>/.claude/hooks: a machine whose own Claude Code settings call hooks
by a project-relative path would otherwise refuse every tool call in the temporary folder.
Exit code 0 — both hooks fired and the undo put the folder back; 1 — they did not; 2 — the CLI did not do the edits.
"""
import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

ASK = ("In the current folder: 1) edit a.txt so its first line reads 'changed' instead of 'one' (use the Edit tool); "
       "2) create b.txt with the single line 'new file' (use the Write tool). Then reply with the word done. Do nothing else.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--hooks", help="folder with hook scripts this machine's own Claude Code settings expect in the project")
    ap.add_argument("--keep", action="store_true", help="leave the temporary folder in place")
    a = ap.parse_args()
    top = pathlib.Path(tempfile.mkdtemp(prefix="mozok-undo-"))
    data, work = top / "data", top / "work"
    (data / "state").mkdir(parents=True)
    work.mkdir()
    os.environ["MOZOK_DATA"] = str(data)          # before the import: the hooks are told where the state folder is
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from aihome_cc import agents, paths, turn_undo
    if not str(paths.STATE).startswith(str(top)):
        print("refusing: the state folder is not the temporary one:", paths.STATE)
        return 1
    try:
        undo = paths.STATE / "agent_undo" / "live"
        settings = agents.guard_settings(top / "cfg", None, str(undo), "live")
        (work / "a.txt").write_text("one\nline two\n", encoding="utf-8")
        (work / "keep.txt").write_text("untouched\n", encoding="utf-8")
        if a.hooks:
            (work / ".claude" / "hooks").mkdir(parents=True)
            for h in pathlib.Path(a.hooks).glob("*.py"):
                shutil.copy(h, work / ".claude" / "hooks")
        version = subprocess.run(["claude", "--version"], capture_output=True, text=True, shell=os.name == "nt").stdout.strip()
        t0 = time.time()
        # the caller may itself be a Claude Code session: its own session variables must not reach the child
        env = {k: v for k, v in os.environ.items() if not (k.startswith("CLAUDE") and k != "CLAUDE_CONFIG_DIR") and not k.startswith("MOZOK")}
        p = subprocess.run(["claude", "-p", ASK, "--settings", settings, "--permission-mode", "acceptEdits", "--model", a.model, "--output-format", "json"],
                           cwd=work, env=env, capture_output=True, text=True, encoding="utf-8", timeout=300, shell=os.name == "nt")
        try:
            said = str(json.loads(p.stdout).get("result"))[:400]
        except ValueError:
            said = (p.stdout or p.stderr)[:400]
        print(f"Claude Code {version}: exit {p.returncode}; it said: {said}")
        edited = (work / "a.txt").read_text(encoding="utf-8").startswith("changed") and (work / "b.txt").exists()
        if not edited:
            print("the CLI did not make both edits, so there is nothing to check")
            return 2
        rows = turn_undo.rows(undo)
        before = sorted(pathlib.Path(r["path"]).name for r in rows if "was" in r)
        after = sorted(pathlib.Path(r["path"]).name for r in rows if r.get("post") is not None or "post" in r)
        print("PreToolUse rows (copy before the edit):", before)
        print("PostToolUse rows (what the agent left):", after)
        plan = turn_undo.plan(undo, t0 - 1, str(paths.STATE))
        print("plan:", [(pathlib.Path(i["path"]).name, i["do"], i.get("why")) for i in plan])
        done = turn_undo.apply(undo, t0 - 1, str(paths.STATE), time.time, turn_undo.token(plan), paths.STATE / "agent_undo" / "undone", "live")
        back = ((work / "a.txt").read_text(encoding="utf-8") == "one\nline two\n" and not (work / "b.txt").exists()
                and (work / "keep.txt").read_text(encoding="utf-8") == "untouched\n")
        print("undo: restored", [pathlib.Path(x).name for x in done["restored"]], "deleted", [pathlib.Path(x).name for x in done["deleted"]], "skipped", len(done["skipped"]))
        good = before == ["a.txt", "b.txt"] and after == ["a.txt", "b.txt"] and back
        print("RESULT:", "both hooks fired and the undo put the folder back" if good else "FAILED")
        return 0 if good else 1
    finally:
        if a.keep:
            print("kept:", top)
        else:
            shutil.rmtree(top, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

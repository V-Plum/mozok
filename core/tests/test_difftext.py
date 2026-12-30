"""AH-224: диф правок агента для показу — з даних інструмента, з номерами рядків, без запису на диск."""
import sys, pathlib, tempfile
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import difftext as d

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
f = tmp / "a.yaml"
f.write_bytes("\r\n".join(f"рядок {i}" for i in range(1, 41)).encode("utf-8"))
before = f.read_bytes()

check("not a file tool or bad data → nothing", d.for_tool("Bash", {"command": "x"}) is None and d.for_tool("Edit", "x") is None
      and d.for_tool("Edit", {"file_path": str(f), "old_string": 1, "new_string": "x"}) is None and d.for_tool("Edit", {"old_string": "a", "new_string": "b"}) is None)

r = d.for_tool("Edit", {"file_path": str(f), "old_string": "рядок 20\nрядок 21", "new_string": "рядок 20\nновий\nрядок 21"})
check("edit: one added line with file line numbers, CRLF files handled", r["added"] == 1 and r["removed"] == 0 and r["lines"][0] == "@@ -20 +20 @@"
      and "+новий" in r["lines"] and " рядок 20" in r["lines"] and r["path"] == str(f) and r["more"] == 0 and r["new"] is False)
r = d.for_tool("Edit", {"file_path": "a.yaml", "old_string": "рядок 5", "new_string": "п'ять"}, cwd=str(tmp))
check("relative path resolves against the chat folder", r["lines"] == ["@@ -5 +5 @@", "-рядок 5", "+п'ять"])
r = d.for_tool("Edit", {"file_path": str(tmp / "nope.txt"), "old_string": "a\nb", "new_string": "a\nc"})
check("unknown file: diff from the tool data alone, no line numbers", r["lines"] == ["@@", " a", "-b", "+c"] and r["removed"] == 1)
r = d.for_tool("Edit", {"file_path": str(f), "old_string": "такого немає", "new_string": "x"})
check("old text not found in the file: still shown, unnumbered", r["lines"] == ["@@", "-такого немає", "+x"])

r = d.for_tool("MultiEdit", {"file_path": str(f), "edits": [{"old_string": "рядок 2\n", "new_string": ""}, {"old_string": "рядок 10", "new_string": "десять"}]})
check("multi-edit: second hunk is numbered in the already edited text", r["lines"][0] == "@@ -2 +2 @@" and "@@ -9 +9 @@" in r["lines"] and r["added"] == 1 and r["removed"] == 2)
check("multi-edit with a broken entry → nothing", d.for_tool("MultiEdit", {"file_path": str(f), "edits": [{"old_string": "a"}]}) is None)

r = d.for_tool("Write", {"file_path": str(tmp / "new.txt"), "content": "a\nb"})
check("write of a new file: all lines added, marked new", r["lines"] == ["+a", "+b"] and r["new"] is True and r["added"] == 2)
r = d.for_tool("Write", {"file_path": str(f), "content": "новий вміст\n"})
check("write over an existing file never shows the old content: only what the agent sent, flagged as a replacement",
      r["lines"] == ["+новий вміст"] and r["replaces"] is True and r["new"] is False and r["removed"] == 0)
(tmp / "bin.dat").write_bytes(b"\0\1\2")
r = d.for_tool("Write", {"file_path": str(tmp / "bin.dat"), "content": "x"})
check("binary target is not read", r["lines"] == ["+x"] and r["replaces"] is True)
r = d.for_tool("Write", {"file_path": str(tmp / "big.txt"), "content": "\n".join("y" * 900 for _ in range(1000))})
check("long diffs and long lines are cut, with the remainder counted", len(r["lines"]) == d.MAX_LINES and r["more"] == 800 and r["lines"][0].endswith("…")
      and len(r["lines"][0]) == d.MAX_WIDTH + 1 and r["added"] == 1000 and r["cut"] is True)
f2 = tmp / "rep.txt"; f2.write_text("x = 1\ny = 2\nx = 1\nz\nx = 1\n", encoding="utf-8")
r = d.for_tool("Edit", {"file_path": str(f2), "old_string": "x = 1", "new_string": "x = 9", "replace_all": True})
check("replace_all says how many places change", r["everywhere"] == 3 and r["lines"][:3] == ["@@ -1 +1 @@", "-x = 1", "+x = 9"])
r = d.for_tool("Edit", {"file_path": str(tmp / "gone.txt"), "old_string": "a", "new_string": "b", "replace_all": True})
check("replace_all on an unreadable file is still flagged", r["everywhere"] == 0)
r = d.for_tool("Edit", {"file_path": str(f2), "old_string": "", "new_string": "a\nb"})
check("empty old text is an insertion, not a removed empty line", r["removed"] == 0 and r["added"] == 2 and "cut" not in r and "everywhere" not in r)
import time as _t
big_a = "\n".join(str(i % 97) for i in range(30000)); big_b = "\n".join(str((i * 7) % 89) for i in range(30000))
t0 = _t.time(); r = d.for_tool("Edit", {"file_path": str(tmp / "none"), "old_string": big_a, "new_string": big_b}); took = _t.time() - t0
check("huge fragments are not diffed line by line", took < 1.0 and r["removed"] == 30000 and r["added"] == 30000)
check("network paths are not read", d._full(r"\\\\deadhost\\share\\x.txt", "") is None and d._full("//deadhost/share/x", "") is None and d._full("a.txt", str(tmp)) is not None)
r = d.for_tool("NotebookEdit", {"notebook_path": "n.ipynb", "new_source": "print(1)"})
check("notebook cell: new source as added lines", r["lines"] == ["+print(1)"] and r["path"] == "n.ipynb")
check("no change → nothing", d.for_tool("Edit", {"file_path": str(f), "old_string": "x", "new_string": "x"}) is None)
check("the file on disk is never touched", f.read_bytes() == before)

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)

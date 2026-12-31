"""AH-231: пам'ять агента — перелік, правка з перевіркою версії, видалення й повернення. Усі записи вигадані."""
import json, pathlib, tempfile
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_memory as am

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)
def raises(kind, f, *a, **kw):
    try: f(*a, **kw)
    except am.MemoryError_ as e: return type(e) is kind
    return False

tmp = pathlib.Path(tempfile.mkdtemp())
CWD, OTHER, FOREIGN = r"D:\My Home", r"D:\Other", r"D:\Secret project"
clock = [1_000_000_000.0]
m = am.AgentMemory(lambda: [CWD, OTHER, CWD.lower(), ""], root=tmp / "projects", trash=tmp / "trash", now=lambda: clock[0])
P = am.slug(CWD)
check("folder name as Claude Code builds it", P == "D--My-Home")
d = tmp / "projects" / P / "memory"

e = m.describe()
check("no memory yet: empty, not an error", e["items"] == [] and e["place"] == P and len(e["places"]) == 1)

d.mkdir(parents=True)
A = '---\nname: boiler\ndescription: "Котел: 1,5 бар"\nmetadata:\n  type: project\n  other: лишити\n---\n\nТиск — 1,5 бар.\n\n**Why:** так вирішив власник.\n'
(d / "boiler.md").write_bytes(A.encode())
(d / "plain.md").write_bytes("Без шапки\r\nдругий рядок\r\n".encode())
INDEX = "# Memory index\n\n- [Котел](boiler.md) — тиск 1,5 бар\n- [Зниклий](gone.md) — файла немає\nсвій рядок\n"
(d / "MEMORY.md").write_bytes(INDEX.encode())
(d / "notes.txt").write_text("не пам'ять", encoding="utf-8")
(tmp / "projects" / am.slug(FOREIGN) / "memory").mkdir(parents=True)
(tmp / "projects" / am.slug(FOREIGN) / "memory" / "x.md").write_text("чуже", encoding="utf-8")

e = m.describe(P)
by = {x["file"]: x for x in e["items"]}
check("records only: no index, no other files", set(by) == {"boiler.md", "plain.md"})
check("title from the index, description from the header", by["boiler.md"]["title"] == "Котел" and by["boiler.md"]["description"] == "Котел: 1,5 бар" and by["boiler.md"]["type"] == "project")
check("not in the index is shown", by["boiler.md"]["listed"] and not by["plain.md"]["listed"])
check("text for the search has no header", "Тиск" in by["boiler.md"]["text"] and "metadata" not in by["boiler.md"]["text"])
check("a project Mozok does not work with is not listed", all(p["id"] != am.slug(FOREIGN) for p in e["places"]))
check("nor read", raises(am.MemoryError_, m.read, am.slug(FOREIGN), "x.md"))
check("an unknown place falls back to the first", m.describe("../..")["place"] == P)
for bad in ("../boiler.md", "..\\boiler.md", "MEMORY.md", "memory.md", "notes.txt", "", "a/b.md", "C:boiler.md", "boiler.md:x.md", ".md"):
    check(f"bad name: {bad!r}", raises(am.MemoryError_, m.read, P, bad))

# ---- правка ----
r = m.read(P, "boiler.md")
s = m.save(P, "boiler.md", r["sha"], "Тиск — 1,7 бар.", description='Котел: "1,7" бар', title="Котел [новий]", hook="тиск\n1,7")
text = (d / "boiler.md").read_bytes().decode()
check("the other header lines stay", "name: boiler" in text and "  other: лишити" in text and text.endswith("\n---\n\nТиск — 1,7 бар.\n"))
check("a quoted description survives", s["description"] == 'Котел: "1,7" бар')
index = (d / "MEMORY.md").read_text(encoding="utf-8")
check("only its line of the index changed", index == INDEX.replace("- [Котел](boiler.md) — тиск 1,5 бар", "- [Котел (новий)](boiler.md) — тиск 1,7"))
check("an old version is refused", raises(am.Changed, m.save, P, "boiler.md", r["sha"], "x"))
check("and the file is untouched", (d / "boiler.md").read_bytes().decode() == text)
check("empty text is refused", raises(am.MemoryError_, m.save, P, "boiler.md", s["sha"], "  \n"))
check("too big is refused", raises(am.MemoryError_, m.save, P, "boiler.md", s["sha"], "я" * am.MAX_FILE))
check("the previous version is kept", any(json.loads(f.read_text(encoding="utf-8"))["text"] == A for f in (tmp / "trash").glob("*.json")))
check("an edit is not offered as a deleted record", m.describe(P)["removed"] == [])
before = len(list((tmp / "trash").glob("*.json")))
m.save(P, "boiler.md", s["sha"], s["body"], description=s["description"], title=s["title"], hook=s["hook"])
check("saving without changes writes nothing", len(list((tmp / "trash").glob("*.json"))) == before and (d / "boiler.md").read_bytes().decode() == text)
r = m.read(P, "plain.md")
m.save(P, "plain.md", r["sha"], "Новий\nтекст")
check("Windows line ends stay", (d / "plain.md").read_bytes() == "Новий\r\nтекст\r\n".encode())
check("a record outside the index is not added silently", "plain.md" not in (d / "MEMORY.md").read_text(encoding="utf-8"))
(d / "multi.md").write_bytes("---\nname: multi\ndescription: >\n  перший\n  другий\ntype: user\n---\nТекст\n".encode())
r = m.read(P, "multi.md")
m.save(P, "multi.md", r["sha"], "Текст", description="один рядок")
check("a folded description is replaced whole", (d / "multi.md").read_bytes().decode() == '---\nname: multi\ndescription: "один рядок"\ntype: user\n---\n\nТекст\n')
(d / "multi.md").unlink()

# ---- видалення й повернення ----
r = m.read(P, "boiler.md")
check("deleting an old version is refused", raises(am.Changed, m.delete, P, "boiler.md", "0" * 24) and (d / "boiler.md").exists())
kid = m.delete(P, "boiler.md", r["sha"])["id"]
check("deleted with its line", not (d / "boiler.md").exists() and "boiler.md" not in (d / "MEMORY.md").read_text(encoding="utf-8") and "свій рядок" in (d / "MEMORY.md").read_text(encoding="utf-8"))
check("offered to return", [(x["id"], x["title"]) for x in m.describe(P)["removed"]] == [(kid, "Котел (новий)")])
check("bad trash id", raises(am.MemoryError_, m.restore, "../x") and raises(am.MemoryError_, m.restore, "1-00000000"))
m.restore(kid)
check("returned byte for byte, with its line", (d / "boiler.md").read_bytes().decode() == text and "- [Котел (новий)](boiler.md) — тиск 1,7" in (d / "MEMORY.md").read_text(encoding="utf-8"))
check("no longer offered", m.describe(P)["removed"] == [])
kid = m.delete(P, "boiler.md", m.read(P, "boiler.md")["sha"])["id"]
(d / "boiler.md").write_text("агент записав знову", encoding="utf-8")
check("a new record of the same name is not overwritten", raises(am.MemoryError_, m.restore, kid) and (d / "boiler.md").read_text(encoding="utf-8") == "агент записав знову")
(d / "raw.md").write_bytes(b"\xff\xfe bad \x80")
kid = m.delete(P, "raw.md", m.read(P, "raw.md")["sha"])["id"]
m.restore(kid)
check("a file that is not UTF-8 returns as it was", (d / "raw.md").read_bytes() == b"\xff\xfe bad \x80")
clock[0] += (am.TRASH_DAYS + 1) * 86400
m.delete(P, "raw.md", m.read(P, "raw.md")["sha"])
check("old copies leave the trash", len(list((tmp / "trash").glob("*.json"))) == 1)
check("no temporary files left", not list(tmp.rglob("*.mozok-tmp")))

# другий проєкт із більшою пам'яттю: типова тека порожня — показуємо ту, де щось є
m2 = am.AgentMemory(lambda: [r"D:\Empty", CWD], root=tmp / "projects", trash=tmp / "trash")
check("an empty default gives way to a place with records", m2.describe()["place"] == P)

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

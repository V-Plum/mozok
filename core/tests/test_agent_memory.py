"""AH-231: пам'ять агента — перелік, правка з перевіркою версії, видалення й повернення. Усі записи вигадані."""
import json, os, pathlib, tempfile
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
CWD, OTHER, FOREIGN = (r"D:\My Home", r"D:\Other", r"D:\Secret project") if os.name == "nt" else ("/srv/My Home", "/srv/Other", "/srv/Secret project")
clock = [1_000_000_000.0]
m = am.AgentMemory(lambda: [CWD, OTHER, CWD.lower(), ""], root=tmp / "projects", trash=tmp / "trash", now=lambda: clock[0])
P = am.slug(CWD)
check("folder name as Claude Code builds it", P == ("D--My-Home" if os.name == "nt" else "-srv-My-Home"))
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
for bad in ("../boiler.md", "..\\boiler.md", "MEMORY.md", "memory.md", "notes.txt", "", "a/b.md", "C:boiler.md", "boiler.md:x.md", ".md", "..md", "a\x00.md"):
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

# ---- опис у кілька рядків: правка самого тексту його не чіпає ----
for name, head, want in (("folded", "description: >\n  перший\n  другий", "перший другий"), ("blank", "description: >-\n  перший\n\n  другий", "перший другий"), ("wrapped", "description: просте довге\n  продовження", "просте довге продовження")):
    src = f"---\nname: x\n{head}\nmetadata:\n  type: user\n---\n\nТекст\n"
    (d / "multi.md").write_bytes(src.encode())
    r = m.read(P, "multi.md")
    check(f"{name}: read whole", r["description"] == want and r["type"] == "user")
    m.save(P, "multi.md", r["sha"], "Новий текст", description=r["description"])
    check(f"{name}: editing the text keeps it", (d / "multi.md").read_bytes().decode() == src.replace("Текст", "Новий текст"))
    m.save(P, "multi.md", m.read(P, "multi.md")["sha"], "Новий текст", description="інше")
    check(f"{name}: replaced whole", (d / "multi.md").read_bytes().decode() == '---\nname: x\ndescription: "інше"\nmetadata:\n  type: user\n---\n\nНовий текст\n')
check("the previous version can be looked at", m.read(P, "multi.md")["previous"]["body"] == "Новий текст\n" and m.read(P, "plain.md")["previous"]["body"].startswith("Без шапки"))
(d / "multi.md").unlink()
(d / "cp.md").write_bytes("текст".encode("cp1251"))
check("a file that is not UTF-8 is not edited", raises(am.MemoryError_, m.save, P, "cp.md", m.read(P, "cp.md")["sha"], "x") and (d / "cp.md").read_bytes() == "текст".encode("cp1251"))
(d / "cp.md").unlink()

# ---- перелік: спільні рядки, продовження, зайнятий файл ----
keep = (d / "MEMORY.md").read_bytes()
(d / "MEMORY.md").write_bytes("- [X](x.md), [Y](y.md) — обидва\n- [Z](./z.md) — довго\n  і далі\n- [W](w.md)\n".encode())
for n in "xyz": (d / f"{n}.md").write_text(n, encoding="utf-8")
m.delete(P, "x.md", m.read(P, "x.md")["sha"])
check("a line with two links stays", "[Y](y.md)" in (d / "MEMORY.md").read_text(encoding="utf-8"))
kid = m.delete(P, "z.md", m.read(P, "z.md")["sha"])["id"]
check("a line goes with its continuation", (d / "MEMORY.md").read_text(encoding="utf-8") == "- [X](x.md), [Y](y.md) — обидва\n- [W](w.md)\n")
m.restore(kid)
check("and returns with it", "- [Z](./z.md) — довго\n  і далі\n" in (d / "MEMORY.md").read_text(encoding="utf-8"))
real = am.AgentMemory._write
def busy(path, data):
    if path.name == "MEMORY.md": raise am.MemoryError_("Не вдалося записати: зайнято")
    return real(path, data)
am.AgentMemory._write = staticmethod(busy)
check("a busy list: nothing is deleted", raises(am.MemoryError_, m.delete, P, "z.md", m.read(P, "z.md")["sha"]) and (d / "z.md").exists())
check("a busy list: nothing is saved", raises(am.MemoryError_, m.save, P, "z.md", m.read(P, "z.md")["sha"], "інше", None, "Назва") and (d / "z.md").read_text(encoding="utf-8") == "z")
am.AgentMemory._write = staticmethod(real)
for n in "yz": (d / f"{n}.md").unlink()
for f in (tmp / "trash").glob("*.json"): f.unlink()
(d / "MEMORY.md").write_bytes(keep)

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

# остання пам'ять не типової теки: видалене звідти можна повернути
od = tmp / "projects" / am.slug(OTHER) / "memory"; od.mkdir(parents=True)
(od / "one.md").write_text("єдиний", encoding="utf-8")
O = am.slug(OTHER)
kid = m.delete(O, "one.md", m.read(O, "one.md")["sha"])["id"]
check("the emptied folder is still shown while there is something to return", m.describe(O)["place"] == O and [x["id"] for x in m.describe(O)["removed"]] == [kid])
m.restore(kid)
check("and it returns", (od / "one.md").read_text(encoding="utf-8") == "єдиний")
clock[0] += 0

# ---- версія запису — це файл разом із рядком переліку; рядок теж можна повернути (рецензія AH-231) ----
rd = tmp / "row" / am.slug(CWD) / "memory"; rd.mkdir(parents=True)
W = am.AgentMemory(lambda: [CWD], root=tmp / "row", trash=tmp / "row-trash")
(rd / "a.md").write_text("текст", encoding="utf-8")
(rd / "MEMORY.md").write_text("- [A](a.md) — перший\n  другий рядок\n- [B](b (1).md) — дужки\n", encoding="utf-8")
(rd / "b (1).md").write_text("б", encoding="utf-8")
r0 = W.read(P, "a.md")
check("a continued line is part of the entry", r0["hook"] == "перший другий рядок")
(rd / "MEMORY.md").write_text((rd / "MEMORY.md").read_text(encoding="utf-8").replace("перший", "новий"), encoding="utf-8")
check("the agent changed only the list line: an edit of the older version is refused", raises(am.Changed, W.save, P, "a.md", r0["sha"], "текст", None, "Назва") and raises(am.Changed, W.delete, P, "a.md", r0["sha"]))
r1 = W.read(P, "a.md"); r2 = W.save(P, "a.md", r1["sha"], "текст", title="Назва")
check("only the title is sent: the rest of the line stays", (r2["title"], r2["hook"]) == ("Назва", "новий другий рядок"))
check("an edit of the list line alone can be taken back", (r2["previous"]["title"], r2["previous"]["hook"], r2["previous"]["body"].strip()) == ("A", "новий другий рядок", "текст"))
b = W.read(P, "b (1).md"); W.save(P, "b (1).md", b["sha"], "б", title="В")
check("a name with brackets is one entry", b["listed"] and (rd / "MEMORY.md").read_text(encoding="utf-8").count("b (1).md") == 1)
kid = W.delete(P, "a.md", W.read(P, "a.md")["sha"])["id"]
good = (rd / "MEMORY.md").read_bytes(); (rd / "MEMORY.md").write_bytes(b"\xff\xfe")
check("an unreadable list: nothing is restored halfway", raises(am.MemoryError_, W.restore, kid) and not (rd / "a.md").exists())
(rd / "MEMORY.md").write_bytes(good); W.restore(kid)
check("...and a retry works", (rd / "a.md").exists() and W.read(P, "a.md")["title"] == "Назва")

# ---- одна пам'ять на репозиторій ----
repo, tree = tmp / "repo", tmp / "tree"
(repo / ".git" / "worktrees" / "tree").mkdir(parents=True); (repo / "sub" / "deep").mkdir(parents=True); tree.mkdir()
(repo / ".git" / "worktrees" / "tree" / "commondir").write_text("../..\n", encoding="utf-8")
(tree / ".git").write_text(f"gitdir: {(repo / '.git' / 'worktrees' / 'tree').as_posix()}\n", encoding="utf-8")
check("a subfolder and a worktree lead to the main copy", am.project_root(str(repo / "sub" / "deep")) == str(repo) and am.project_root(str(tree)) == str(repo))
check("a trailing slash changes nothing", am.project_root(CWD + os.sep) == CWD)
m3 = am.AgentMemory(lambda: [str(tree)], root=tmp / "projects", trash=tmp / "trash3")
check("the page opens the memory of the repository", m3.describe()["place"] == am.slug(str(repo)))
m3.settings = tmp / "settings.json"; m3.settings.write_text('{"autoMemoryDirectory": "~/m"}', encoding="utf-8")
check("a moved memory is told", m3.describe()["moved"] is True and m.describe()["moved"] is False or m.settings.exists())

# другий проєкт із більшою пам'яттю: типова тека порожня — показуємо ту, де щось є
m2 = am.AgentMemory(lambda: [r"D:\Empty", CWD], root=tmp / "projects", trash=tmp / "trash")
check("an empty default gives way to a place with records", m2.describe()["place"] == P)

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

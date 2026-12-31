"""Жоден файл коду не розростається: межа 800 рядків, далі — ділити за темами (AH-265, docs/ARCHITECTURE.md, «3а»).

Довжини рядка це не стосується. Впав цей набір — винести окрему тему в свій модуль, а не піднімати числа нижче.
"""
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
LIMIT = 800
ROOTS = ["core", "app/src", "app/src-tauri/src", "app/scripts", "scripts", "integrations"]
ALONE = ["build.py", "stage.py"]
KINDS = {".py", ".pyw", ".svelte", ".ts", ".js", ".mjs", ".rs", ".css"}
SKIP = {"node_modules", "target", "__pycache__", ".venv", "gen"}
DICTIONARIES = {"core/aihome_cc/i18n.py", "app/src/lib/i18n.en.ts"}      # самі пари рядків перекладу, без логіки
SLACK = 40                                 # файл зменшився помітно — число нижче теж зменшити, інакше він відросте назад
# Більші за межу з часів до правила: їм можна лише меншати. Розділили — прибрати рядок звідси.
OLD = {
    "core/aihome_cc/profile.py": 1060,
    "core/tests/test_web_access.py": 1038,
    "core/aihome_cc/agent_gateway.py": 974,
    "app/src-tauri/src/voice.rs": 912,
    "core/tests/test_chats.py": 896,
    "core/aihome_cc/network.py": 875,
    "app/src/lib/pages/Data.svelte": 871,
    "app/src/lib/types.ts": 857,
}

ok = fail = 0


def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond:
        print("FAIL", name)


def too_big(sizes: dict, old: dict, limit: int = LIMIT) -> list:
    return [f"{p}: {n} рядків, межа {old.get(p, limit)}" for p, n in sorted(sizes.items()) if n > old.get(p, limit)]


def loose(sizes: dict, old: dict) -> list:
    return [f"{p}: уже {sizes.get(p, 0)} рядків, а в переліку {n} — зменшіть число" for p, n in sorted(old.items()) if sizes.get(p, 0) < n - SLACK]


sizes = {}
for found in [*((REPO / root).rglob("*") for root in ROOTS), [REPO / a for a in ALONE]]:
    for p in found:
        rel = p.relative_to(REPO)
        if p.suffix in KINDS and p.is_file() and not SKIP & set(rel.parts) and rel.as_posix() not in DICTIONARIES:
            sizes[rel.as_posix()] = len(p.read_bytes().splitlines())

check("файли коду знайдено", len(sizes) > 200)
for line in too_big(sizes, OLD):
    check("завеликий файл — " + line, False)
for line in loose(sizes, OLD):
    check("перелік відстав — " + line, False)
check("перелік старих великих файлів чинний", all(sizes.get(p, 0) > LIMIT for p in OLD))
check("новий великий файл помітно", too_big({"a.py": 801}, {}) != [] and too_big({"a.py": 800}, {}) == [])
check("старий великий файл не росте", too_big({"a.py": 901}, {"a.py": 900}) != [] and too_big({"a.py": 850}, {"a.py": 900}) == [])
check("зменшений файл не відростає", loose({"a.py": 850}, {"a.py": 900}) != [] and loose({"a.py": 870}, {"a.py": 900}) == [])
print(f"{ok} ok, {fail} fail")
sys.exit(bool(fail))

"""Запит на схвалення англійською (AH-189): кожне застереження й пояснення з коду має переклад, а вміст людини — ні."""
import ast, pathlib, re
import _env
from aihome_cc import adapt, i18n
from aihome_cc.i18n import tr

ok = fail = 0
def check(name, cond, got=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name, got)

CORE = pathlib.Path(i18n.__file__).parent
CYR = re.compile(r"[а-яіїєґ]", re.I)
en = lambda s: tr(s, "en")


def texts(node, sample) -> list[str]:
    """Усі тексти, які може дати вираз: сталі, f-рядки з підставленими зразками, гілки «якщо», склеювання."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.Name) and node.id == "WAS":
        return [adapt.WAS]
    if isinstance(node, ast.JoinedStr):
        out = [""]
        for v in node.values:
            add = [v.value] if isinstance(v, ast.Constant) else texts(v.value, sample) or ["script.a" if "{why}" in ast.unparse(node) and ast.unparse(v.value) == "e" else sample(ast.unparse(v.value))]
            out = [a + b for a in out for b in add]
        return out
    if isinstance(node, ast.IfExp):
        return texts(node.body, sample) + texts(node.orelse, sample)
    if isinstance(node, ast.BoolOp):
        return [t for v in node.values for t in texts(v, sample)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = (texts(x, sample) or ["" if isinstance(x, ast.Name) else "5"] for x in (node.left, node.right))
        return [a + b for a in left for b in right]
    return []


def sample(expr: str) -> str:
    return {"eid": "script.a", "service": "light.turn_on", "why": "описано в YAML", "e": "script.a: описано в YAML; у тексті це було раніше.",
            "dom": "mqtt", "p['id']": "3", "tail": "", "band": "5", "KINDS[kind]": "скрипт"}.get(expr, "5")


# ---- застереження: усе, що код додає до notes ----
seen = 0
for f in ("ha_check.py", "ha_limits.py"):
    for n in ast.walk(ast.parse((CORE / f).read_text(encoding="utf-8"))):
        args = []
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "append" and ast.unparse(n.func.value) in ("notes", "n"):
            args = n.args
        elif isinstance(n, ast.Return) and isinstance(n.value, ast.List):
            args = n.value.elts
        for t in [t for a in args for t in texts(a, sample) if CYR.search(t)]:
            seen += 1
            check(f"{f}: a warning has English", not CYR.search(en(f"⚠ {t}\n\nalias: x")), en(f"⚠ {t}\n\nalias: x"))
check("the warnings were found in the code", seen >= 14, seen)

# ---- назва й пояснення: п'ятірки (параметри, ризик, назва, ціль, пояснення) ----
seen = 0
for f in ("agent_gateway.py", "standing_rules.py", "ha_tools.py", "ha_check.py", "network_mcp.py", "data.py", "eyes.py", "ha_ops.py", "adapt.py", "setup_mcp.py"):
    for n in ast.walk(ast.parse((CORE / f).read_text(encoding="utf-8"))):
        if not (isinstance(n, ast.Return) and isinstance(n.value, ast.Tuple) and len(n.value.elts) == 5):
            continue
        for what, node in (("title", n.value.elts[2]), ("summary", n.value.elts[4])):
            of = (lambda e: "5" if e == "why" else sample(e)) if f == "adapt.py" else sample
            for t in [t for t in texts(node, of) if CYR.search(t)]:
                seen += 1
                check(f"{f}:{n.lineno}: {what} has English", not CYR.search(en(t)), repr(en(t)))
check("the explanations were found in the code", seen >= 20, seen)

# ---- складені тексти ----
long = "⚠ Усередині script.a: script.b: дії задає шаблон (blueprint); у тексті це було раніше. У тексті це було раніше."
check("nested warning", en(long) == "⚠ Inside script.a: script.b: its actions come from a blueprint; it was in the text before. It was in the text before.", en(long))
fires = "ⓘ За останні 7 доби тригери спрацювали б разів: 12 (умови не враховано); востаннє 01.02 10:00, 02.02 11:30. Не пораховано: sun, template."
check("how often the triggers fire", en(fires) == "ⓘ Over the last 7 days the triggers would have fired 12 times (conditions are not counted); most recently 01.02 10:00, 02.02 11:30. Not counted: sun, template.", en(fires))
body = "\nalias: Світло · ґанок\ndescription: |\n  ⚠ light.turn_on: ціль обчислює шаблон."
got = en("⚠ light.turn_on: ціль обчислює шаблон." + "\n" + fires + "\n" + body)
check("what the person approves stays word for word", got.endswith("\n" + body) and got.startswith("⚠ light.turn_on: a template works out the target.\nⓘ Over"), got)
check("a text without warnings is not touched", en("alias: Світло\n⚠ light.turn_on: ціль обчислює шаблон.") == "alias: Світло\n⚠ light.turn_on: ціль обчислює шаблон.")
radio = "Потужність: high → low\nКанал: 1 → 6\n⚠ Новий канал може заважати мережі Zigbee.\nКлієнтів на цьому радіо: 3; під час зміни вони можуть відпасти на кілька секунд."
check("a radio change in full", not CYR.search(en(radio)), en(radio))
check("names inside stay", en("Точка: Вітальня. На інші клієнт більше не переходитиме.") == "Access point: Вітальня. The client will not move to others any more.")
check("deleted text is kept as is", en("Копія лишиться в Mozok, її можна буде повернути.\n\nalias: Світло") == "A copy stays in Mozok and can be put back.\n\nalias: Світло")
check("words of an agent are not translated", en("У термінал сесії буде набрано й надіслано текст: «успішно»").endswith("“успішно”"))
check("an unknown warning is shown, not lost", en("⚠ Щось нове.\n\nalias: x") == "⚠ Щось нове.\n\nalias: x")
check("ukrainian is not touched", tr(long, "uk") == long)

print(f"{ok} ok, {fail} failed"); raise SystemExit(bool(fail))

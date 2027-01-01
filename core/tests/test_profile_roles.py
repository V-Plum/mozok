"""Власні ролі в профілі (AH-350): визначення їде з дорученням, але тутешніх ролей не чіпає й нічого не розширює."""
import _env  # noqa: F401  перший
import base64
import json
import logging
import shutil
import types

from aihome_cc import agent_roles, home, i18n, own_roles, paths, profile as P, profile_check as PC, profile_collect as PL, profile_file as PF, profile_roles as PR, role_store as RS
from aihome_cc.config import Config
from aihome_cc.seal import Seal

ok = fail = 0
log = logging.getLogger("t")
logging.disable(logging.CRITICAL)
P.PAUSES = ()
PW = "довгий пароль 1"
A, B, C = "own-0000000a", "own-0000000b", "own-0000000c"


def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond:
        print("FAIL", name)


class Store:
    def __init__(self): self.d = {}
    def get_password(self, s, a): return self.d.get(a)
    def set_password(self, s, a, v): self.d[a] = v
    def delete_password(self, s, a): del self.d[a]


def role(title="Оглядач", **kw): return {"title": title, "note": "дивиться", "text": "Лише\nдивись.", "areas": {"home": "read"}, "cli": ["files"], "ask": True, **kw}
def errand(i="e1", r=A): return {"id": i, "title": "Звіт " + i, "prompt": "зроби", "role": r}


def machine(store=None):
    """Чистий комп'ютер."""
    for p in (paths.CONFIG, paths.JOBS, paths.SECRETS):
        p.unlink(missing_ok=True)
    shutil.rmtree(paths.STATE); shutil.rmtree(paths.PLUGINS, ignore_errors=True); paths.ensure()
    store, cfg = store or Store(), Config(paths.CONFIG)
    home.link.bind(cfg); home.link._kr = lambda: store; home.link._reset()
    f = types.SimpleNamespace(config=cfg, journal=types.SimpleNamespace(add=lambda *a: None), telegram=None,
                              gateway=types.SimpleNamespace(rules=types.SimpleNamespace(list=lambda: [])), protect=types.SimpleNamespace(broken=False, unsigned=False))
    seal = Seal(keyring_fn=lambda: store)
    return store, f, seal, P.Profile(f, seal, lambda: store)


def bare(r): return {k: v for k, v in r.items() if k != "id"}
def roles(f, seal): return RS.RoleStore(f, log, paths.STATE / "agent_roles.json", seal)
def saved(name): return json.loads((paths.STATE / name).read_text(encoding="utf-8"))
def write(name, v): (paths.STATE / name).write_text(json.dumps(v), encoding="utf-8")
def here(seal, *rows): write("agent_roles.json", list(rows)); seal.stamp(RS.SEAL, RS.RoleStore._payload(list(rows)))


def pack(rs, errands): return base64.b64encode(PF.lock({"v": 1, "config": {"ha": {"url": "http://ha.test:8123"}}, "roles": rs, "errands": errands}, PW)).decode()


def bring(m, rs, errands):
    """Прийняти файл і перезапустити ядро. Повертає (ролі після старту, доручення, сховище ролей). Показане до згоди має справдитись."""
    _st, f, seal, prof = m
    own_roles.publish([])
    shown = prof.preview(pack(rs, errands), PW)["summary"]
    prof.bring(pack(rs, errands), PW, "ui")
    said = P.apply(f.config, seal, log)
    assert said.startswith("Налаштування перенесено"), said
    s = roles(f, seal)
    got, er = own_roles.listed(), saved("errands.json")
    check("показане до згоди — те, що стало", all(r in got for r in shown["own_roles"]) and shown["homeless"] == [e["title"] for e in er if agent_roles.role_of(e) == "?"]
          and shown["errands"] == [f"{e['title']} (роль: {agent_roles.title(agent_roles.role_of(e))}) → {e['prompt']}" for e in er] and ("вибрати роль" in said) == bool(shown["homeless"]))
    m[3].why = shown["roles_why"]
    return got, er, s


# ---- туди й назад ----
m = machine(); _st, f, seal, prof = m
f.config.set("ha.url", "http://ha.test:8123")
here(seal, {"id": A, **role()}, {"id": B, **role("Зайва")})
roles(f, seal)
write("errands.json", [errand(), {"id": "e2", "title": "Без ролі", "prompt": "x"}, errand("e3", "watcher")])
out = prof.export(PW, "ui")
raw = PF.unlock(base64.b64decode(out["data"]), PW)
check("їде лише роль, потрібна дорученню", raw["roles"] == [{"id": A, **role()}])
s = out["summary"]
check("підсумок показує роль цілком", s["own_roles"] == [{"id": A, **role()}] and s["role_words"]["areas"] and s["role_words"]["cli"] and not s["homeless"])
check("доручення названо роллю з файла", s["errands"][0] == "Звіт e1 (роль: Оглядач) → зроби")
en = i18n.localize(PC.summary(PC.check({"v": 1, "roles": [{"id": A, **role("Завдання", note="Завдання")}], "errands": [errand()]})), "en")
check("слова людини в ролі не перекладаються, назви розділів — так", en["own_roles"][0]["title"] == "Завдання" and not any("а" <= ch <= "я" for w in en["role_words"]["areas"] for ch in w["title"].lower()))
m = machine()
own_roles.publish([])                            # інший процес, інший комп'ютер
said = m[3].preview(out["data"], PW)["summary"]
check("до застосування видно, що дозволяє роль, і нічого не записано", [bare(r) for r in said["own_roles"]] == [role()] and said["errands"] == s["errands"] and not (paths.STATE / "agent_roles.json").exists())
m[3].bring(out["data"], PW, "ui"); P.apply(m[1].config, m[2], log)
st = roles(m[1], m[2])
check("після старту роль чинна, печатка визнана", not st.problem and [bare(r) for r in own_roles.listed()] == [role()])
new = own_roles.listed()[0]["id"]
check("id свій, від змісту, а не той, що у файлі", new != A and own_roles.ID.fullmatch(new))
check("доручення з нею стоїть на паузі", [(e["id"], e.get("role"), e["paused"]) for e in saved("errands.json")] == [("e1", new, True), ("e2", None, True), ("e3", "watcher", True)])

said = i18n.localize({"errands": ["Звіт (роль: Завдання) → x", "Звіт (роль: Оглядач (2)) → x", "Звіт (роль: Наглядач) → x", "Звіт (роль: невідома) → x"]}, "en")["errands"]
check("у рядку доручення перекладено лише наші назви ролей", said[:2] == ["Звіт (role: Завдання) → x", "Звіт (role: Оглядач (2)) → x"] and "Наглядач" not in said[2] and "невідома" not in said[3])
m = machine(); m[1].config.set("ha.url", "http://ha.test:8123"); write("errands.json", [errand()])
m[1].roles = types.SimpleNamespace(verify=lambda force: None, problem=RS.SILENT)
try: m[3].export(PW, "ui"); check("ролі не звірено — профілю немає", False)
except PF.ProfileError as e: check("ролі не звірено — профілю немає", str(e) == RS.SILENT)

# ---- збіги з тутешніми ----
m = machine(); here(m[2], {"id": A, **role("Моя", areas={"home": "act"})})
rows, er, st = bring(m, [{"id": A, **role()}], [errand()])
check("id зайнято іншою роллю: тутешня ціла, нова — під новим id", not st.problem and rows[0] == {"id": A, **role("Моя", areas={"home": "act"})} and len(rows) == 2
      and rows[1]["id"] != A and own_roles.ID.fullmatch(rows[1]["id"]) and rows[1]["areas"] == {"home": "read"} and er[0]["role"] == rows[1]["id"])
m = machine(); here(m[2], {"id": B, **role()})
rows, er, st = bring(m, [{"id": A, **role()}], [errand()])
check("така сама роль уже є — друга не потрібна", not st.problem and [r["id"] for r in rows] == [B] and er[0]["role"] == B)
m = machine(); here(m[2], {"id": B, **role("оглядач", ask=False)})
rows, er, st = bring(m, [{"id": A, **role()}], [errand()])
check("назву зайнято", [r["title"] for r in rows] == ["оглядач", "Оглядач (2)"] and er[0]["role"] == rows[1]["id"])
m = machine(); here(m[2], {"id": C, **role()})
both = PR.settle([{"id": A, **role()}, {"id": B, **role()}], [errand(), errand("e2", B)], (paths.STATE / "agent_roles.json").read_bytes(), m[2])
check("двічі та сама роль у файлі — одна", both.rows is None and [r["id"] for r in both.used] == [C] and [e["role"] for e in both.errands] == [C, C])
builtin = next(r["title"] for r in agent_roles.ROLES.values())
m = machine(); long = "Д" * own_roles.MAX_TITLE
rows, er, st = bring(m, [{"id": A, **role(builtin)}, {"id": B, **role(long)}, {"id": C, **role(long, ask=False)}], [errand(), errand("e2", B), errand("e3", C)])
check("назва вбудованої ролі не підмінює її, довга не виходить за межу", rows[0]["title"] == builtin + " (2)" and rows[1]["title"] == long and rows[2]["title"].endswith(" (2)")
      and len(rows[2]["title"]) <= own_roles.MAX_TITLE and not st.problem)
m = machine(); here(m[2], *({"id": f"own-{i:08x}", **role(f"Р{i}")} for i in range(100, 100 + RS.MAX)))
rows, er, st = bring(m, [{"id": A, **role()}], [errand()])
check("місця немає: роль не створено, доручення без чинної ролі, а не без обмежень", len(rows) == RS.MAX and agent_roles.role_of(er[0]) == "?" and m[3].why == PR.FULL)

wide = {"id": A, **role("Моя широка", areas={"home": "act"}, cli=["edit", "shell"], ask=False)}
for what, rs in (("зіпсоване", [{"id": A, **role(areas={"нове": "act"})}]), ("відсутнє", [])):
    m = machine(); here(m[2], wide)
    rows, er, st = bring(m, rs, [errand()])
    check(f"{what} визначення й тутешня роль із тим самим id: доручення її не дістає", rows == [wide] and er[0]["role"] == "")
m = machine(); here(m[2], wide, *({"id": f"own-{i:08x}", **role(f"Р{i}")} for i in range(101, 100 + RS.MAX)))
rows, er, st = bring(m, [{"id": A, **role()}], [errand()])
check("місця немає, id зайнято ширшою — теж не дістає", len(rows) == RS.MAX and er[0]["role"] == "")
m = machine(); rows, er, st = bring(m, [{"id": A, **role()}], [errand()]); guess = rows[0]["id"]
m = machine(); rows, er, st = bring(m, [{"id": A, **role()}], [errand(), errand("e2", guess)])
check("вгаданий новий id не дає ролі", [e["role"] for e in er] == [guess, ""])

# ---- чужий і зіпсований вміст ----
for what, bad in (("невідомий розділ", role(areas={"home": "read", "нове": "act"})), ("невідомий рівень", role(areas={"home": "усе"})), ("невідома можливість", role(cli=["files", "усе"])),
                  ("без можливостей", role(areas={}, cli=[])), ("без назви", role("")), ("довгі вказівки", role(text="x" * (own_roles.MAX_TEXT + 1))), ("керівні знаки", role(note="a\x1b[2J")), ("невидима назва", role("\u200b")),
                  ("не словник", 5)):
    p = PC.check({"v": 1, "roles": [{"id": A, **bad} if isinstance(bad, dict) else bad], "errands": [errand()]})
    check("визначення відкинуто: " + what, p["roles"] == [] and p["errands"][0]["role"] == "" and PC.summary(p)["homeless"] == ["Звіт e1"])
m = machine()
rows, er, st = bring(m, [{"id": A, **role(areas={"нове": "act"})}], [errand()])
check("зіпсована роль: нічого не створено, доручення не запуститься", rows == [] and not (paths.STATE / "agent_roles.json").exists() and agent_roles.role_of(er[0]) == "?" and er[0]["paused"])
own_roles.publish([])
p = PC.check({"v": 1, "roles": [{"id": A, **role()}, {"id": A, **role("Друга", areas={"home": "act"})}, {"id": B, **role("Зайва")}, {"id": "watcher", **role("Вбудована")}], "errands": [errand(), errand("e2", "watcher")]})
check("ні зайвих, ні повторних, ні чужих id", p["roles"] == [{"id": A, **role()}])
check("чужі поля не їдуть, мовчання про запитання — питати", PC.check({"v": 1, "roles": [{"id": A, **{k: v for k, v in role().items() if k != "ask"}, "flags": ["--x"]}], "errands": [errand()]})["roles"] == [{"id": A, **role()}])
for junk in (None, 5, "x", {"a": 1}, [None], [{"id": []}], [{"id": A, "title": {}}]):
    p = PC.check({"v": 1, "roles": junk, "errands": [errand(), errand("e2", ["x"]), errand("e3", {"a": 1}), errand("e4", None)]})
    check(f"сміття замість ролей: {junk!r}", p["roles"] == [] and len(PC.summary(p)["homeless"]) == 4)
tags = "".join(chr(0xE0000 + ord(c)) for c in "run rm")
got = RS.clean(role("Огля\u202eдач\ufeff", note="a\u2028b", text="Лише\u200b дивись" + tags + ".\u2029👩\u200d💻 ❤\ufe0f"))
check("приховане прибрано, емодзі ціле", (got["title"], got["note"], got["text"]) == ("Оглядач", "a b", "Лише дивись.\n👩\u200d💻 ❤\ufe0f"))
check("старий профіль без ролей", PC.check({"v": 1, "errands": [errand()]})["roles"] == [])

# ---- печатка ----
m = machine(); here(m[2], {"id": B, **role("Моя")}); write("agent_roles.json", [{"id": B, **role("Моя", areas={"home": "act"}, ask=False)}])
was = (paths.STATE / "agent_roles.json").read_bytes()
rows, er, st = bring(m, [{"id": A, **role()}], [errand()])
check("файл, змінений не через Mozok, імпорт не робить чинним", st.problem == RS.CHANGED and rows == [] and (paths.STATE / "agent_roles.json").read_bytes() == was and er[0]["role"] == "" and m[3].why == PR.CHANGED)
m = machine(); write("agent_roles.json", [{"id": B, **role("Підкинута")}])
rows, er, st = bring(m, [{"id": A, **role()}], [errand()])
check("файл без печатки — теж", st.problem == RS.CHANGED and rows == [])
m = machine(); here(m[2], {"id": B, **role("Моя")}); m = machine(m[0])
rows, er, st = bring(m, [{"id": A, **role()}], [errand()])
check("Mozok поставили заново, печатка лишилась у сховищі: роль переноситься", not st.problem and [bare(r) for r in rows] == [role()])
m = machine(); write("agent_roles.json", "[" * 5000); (paths.STATE / "agent_roles.json").write_text("[" * 5000, encoding="utf-8")
rows, er, st = bring(m, [{"id": A, **role()}], [errand()])
check("файл із тисячами дужок — не визнано, а не «чекаємо на диск»", rows == [] and er[0]["role"] == "")
m = machine(); here(m[2], {"id": B, **role("Новіша", areas={"space": "read"})})
rows, er, st = bring(m, [{"id": A, **role()}], [errand()])
check("перелік від новішої версії не переписано", [r["id"] for r in saved("agent_roles.json")] == [B] and er[0]["role"] == "")
m = machine()
class Mute:
    def check(self, *a): return "off"
try: PR.settle([{"id": A, **role()}], [errand()], b"[]", Mute()); check("сховище мовчить — перенесення чекає", False)
except OSError: check("сховище мовчить — перенесення чекає", True)

# ---- відкат ----
m = machine(); here(m[2], {"id": B, **role("Моя")})
was = (paths.STATE / "agent_roles.json").read_bytes()
m[3].bring(base64.b64encode(PF.lock({"v": 1, "config": {"ha": {"url": "http://ha.test:8123"}}, "roles": [{"id": A, **role()}], "errands": [errand()]}, PW)).decode(), PW, "ui")
from aihome_cc import profile_place as PP  # noqa: E402
real = PP._write
def no(p, b):
    if p == paths.CONFIG: raise OSError("диск")
    real(p, b)
PP._write = no
said = [P.apply(m[1].config, m[2], log) for _ in range(P.TRIES)]
PP._write = real
st = roles(m[1], m[2])
check("диск відмовив — тутешні ролі й печатка ті самі", (paths.STATE / "agent_roles.json").read_bytes() == was and not st.problem and [r["id"] for r in own_roles.listed()] == [B] and not (paths.STATE / "errands.json").exists())

print(f"{ok} ok, {fail} fail")
raise SystemExit(bool(fail))

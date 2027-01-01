"""Перенесення профілю (AH-218) і збої: живлення зникає, диск чи сховище паролів відмовляють — на КОЖНІЙ операції по черзі.

Після збою й кількох чистих стартів буває лише два підсумки: «перенесено» або «як було», без зайвих ключів і файлів."""
import _env  # noqa: F401  перший
import base64
import collections
import json
import logging
import os
import pathlib
import shutil
import types

from aihome_cc import home, paths, profile as P, profile_file as PF, profile_collect as PL, profile_place as PP
from aihome_cc.config import Config
from aihome_cc.seal import Seal

ok = fail = 0
log = logging.getLogger("t")
logging.disable(logging.CRITICAL)
os.fsync = lambda fd: None                       # сотні перенесень підряд: на диск вони не поспішають
PF._key = lambda pw, salt: b"k" * 32
P.PAUSES = ()                                     # повтори відкату одразу — окремо; тут доводимо, що вистачає й наступного старту
PW = "довгий пароль 1"
MINE = {"router:r1": "mine"}
MOVED = {PL.HOME_TOKEN: "tok-home", PL.TELEGRAM: "tok-tg", "router:r1": "tok-router"}
GOOD = {"v": 1, "secrets": dict(MOVED), "secrets_file": "mqtt_cc: tok-mqtt\n", "telegram": {"chat_id": "-1"}, "checks": ["disk"],
        "config": {"ha": {"url": "http://ha.test:8123"}, "network": {"routers": [{"id": "r1", "type": "x", "url": "https://r.test"}]}},
        "jobs": [{"id": "clean", "title": "Прибирання", "kind": "native", "command": ["x"], "daily": "04:00"}],
        "errands": [{"id": "e1", "title": "Звіт", "prompt": "зроби", "role": "own-0000000a"}],
        "roles": [{"id": "own-0000000a", "title": "Оглядач", "areas": {"home": "read"}, "cli": [], "ask": True}], "protected": {"patterns": ["switch.gate"], "legacy": []},
        "plugins": {"mine": {"plugin.yaml": base64.b64encode(b"id: mine\n").decode()}}}
write, unlink, read_text, read_bytes = PP._write, pathlib.Path.unlink, pathlib.Path.read_text, pathlib.Path.read_bytes


def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond:
        print("FAIL", name)


class Power(BaseException):
    pass


class Store:
    def __init__(self): self.d = dict(MINE)
    def get_password(self, s, a): return self.d.get(a)
    def set_password(self, s, a, v): self.d[a] = v
    def delete_password(self, s, a): del self.d[a]


def machine(store):
    cfg = Config(paths.CONFIG)
    home.link.bind(cfg); home.link._kr = lambda: store; home.link._reset()
    f = types.SimpleNamespace(config=cfg, journal=types.SimpleNamespace(add=lambda *a: None), telegram=None)
    seal = Seal(keyring_fn=lambda: store)
    return f, seal, P.Profile(f, seal, lambda: store)


def fresh(give=True):
    for p in (paths.CONFIG, paths.JOBS, paths.SECRETS):
        p.unlink(missing_ok=True)
    shutil.rmtree(paths.STATE); shutil.rmtree(paths.PLUGINS, ignore_errors=True); paths.ensure()
    st = Store(); m = machine(st)
    if give:
        bring(m)
    return (st, *m)


def bring(m): return m[2].bring(base64.b64encode(PF.lock(GOOD, PW)).decode(), PW, "ui")


class Fault:
    """before/after — живлення зникло до чи після k-ї операції; once — вона одна відмовила; down — відтоді відмовляє все (only: сховище або диск)."""
    def __init__(self, k, mode, only=None): self.k, self.mode, self.only, self.names = k, mode, only, []

    def op(self, name, kind, fn):
        if self.only and kind != self.only:
            return fn()
        self.names.append(name)
        n = len(self.names)
        if n == self.k:
            if self.mode == "after":
                fn()
            raise Power if self.mode in ("before", "after") else OSError(name)
        if self.k and n > self.k and self.mode == "down":
            raise OSError(name)
        return fn()

    def run(self, st, fn):
        st.get_password = lambda s, a: self.op("get " + a, "vault", lambda: Store.get_password(st, s, a))
        st.set_password = lambda s, a, v: self.op("set " + a, "vault", lambda: Store.set_password(st, s, a, v))
        st.delete_password = lambda s, a: self.op("del " + a, "vault", lambda: Store.delete_password(st, s, a))
        P._write = PP._write = lambda p, t: self.op("write " + p.name, "disk", lambda: write(p, t))
        pathlib.Path.unlink = lambda p, *a, **k: self.op("unlink " + p.name, "disk", lambda: unlink(p, *a, **k))
        try:
            return fn()
        except (Power, PF.ProfileError) as e:
            return e
        finally:
            del st.get_password, st.set_password, st.delete_password
            P._write = PP._write = write; pathlib.Path.unlink = unlink


def outcome(st, seal) -> str:
    keys = {a: v for a, v in st.d.items() if a != seal._user}
    left = [a for a in keys if a.startswith((PP.NEW, PP.BEFORE))] + [f.name for f in (P.STAGED, P.KEYS, *P._junk()) if f.exists()]
    conf = Config(paths.CONFIG).get("ha.url") == "http://ha.test:8123"
    there = {conf, paths.JOBS.exists(), paths.SECRETS.exists(), *((paths.STATE / n).exists() for n in ("errands.json", "agent_roles.json", "telegram.json", "ha_protected.json")),
             (paths.PLUGINS / "mine").exists()}
    if left or len(there) > 1:
        return f"половина: {left} {there}"
    return "перенесено" if conf and keys == MOVED else "як було" if not conf and keys == MINE else f"не ті ключі: {sorted(keys.items())}"


def once(what, k, mode, only=None):
    st, f, seal, prof = fresh(what != "прийняття")
    fault = Fault(k, mode, only)
    said = fault.run(st, {"прийняття": lambda: bring((f, seal, prof)), "старт": lambda: P.apply(f.config, seal, log), "скасування": lambda: prof.cancel("ui")}[what])
    for _ in range(3):
        f, seal, prof = machine(st); P.apply(f.config, seal, log)
    return fault.names, said, outcome(st, seal)


for what in ("прийняття", "старт", "скасування"):
    for mode, only in (("before", None), ("after", None), ("once", None), ("down", "vault"), ("down", "disk")):
        names, bad, seen = once(what, None, mode, only)[0], [], collections.Counter()
        for k in range(1, len(names) + 1):
            _n, said, got = once(what, k, mode, only)
            seen[got] += 1
            # скасували й людині сказали «скасовано» — отже, не переноситься
            if got not in ("перенесено", "як було") or (what == "скасування" and isinstance(said, dict) and got != "як було") or (what == "старт" and got != "перенесено"):
                bad.append((k, names[k - 1], repr(said)[:60], got))
        for b in bad[:5]:
            print("   ", *b)
        check(f"{what}, {mode} {only or ''}: {len(names)} операцій, {dict(seen)}", len(names) >= 8 and not bad)


def half(st, f, seal, at="router:r1"):
    """Живлення зникло посеред заміни ключів."""
    def put(s, a, v):
        Store.set_password(st, s, a, v)
        if a == at:
            raise Power
    st.set_password = put
    try:
        P.apply(f.config, seal, log)
    except Power:
        pass
    del st.set_password
    return machine(st)


def busy(*files):
    """Названі файли зайняті: ні прочитати, ні стерти."""
    def no(fn):
        def g(p, *a, **k):
            if p in files:
                raise PermissionError("зайнято")
            return fn(p, *a, **k)
        return g
    pathlib.Path.unlink, pathlib.Path.read_text, pathlib.Path.read_bytes = no(unlink), no(read_text), no(read_bytes)


def free(): pathlib.Path.unlink, pathlib.Path.read_text, pathlib.Path.read_bytes = unlink, read_text, read_bytes


def refused(fn):
    try:
        fn()
    except PF.ProfileError as e:
        return "Спробуйте ще раз" in str(e)
    return False


# запис про обірвану спробу не прочитався — це не «відкочувати нічого»
st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal)
busy(PP.TRIED); said = P.apply(f.config, seal, log); gone = refused(lambda: prof.cancel("ui")); free()
check("запис зайнятий — чекаємо", said == P.WAITS and gone and P.pending())
st.get_password = lambda *a: (_ for _ in ()).throw(OSError())
check("сховище мовчить — «скасовано» не кажемо", refused(lambda: prof.cancel("ui")) and P.pending()); del st.get_password
prof.cancel("ui"); f, seal, prof = machine(st); P.apply(f.config, seal, log); check("звільнилось — як було", outcome(st, seal) == "як було")

# обрив, неповний відкат, а тоді людина налаштувала своє
st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal)
busy(paths.JOBS); said = P.apply(f.config, seal, log); free()
f.config.set("network.routers", [{"id": "own", "url": "https://own.test"}]); st.d["router:own"] = "tok-own"; st.d["router:r1"] = "tok-changed"
f, seal, prof = machine(st); P.apply(f.config, seal, log)
check("своє після неповного відкату лишається", said == P.WAITS and f.config.get("network.routers")[0]["id"] == "own" and not P.pending())
check("і ключі теж свої", {a: v for a, v in st.d.items() if a != seal._user} == {"router:own": "tok-own", "router:r1": "tok-changed"})

# та сама історія, але ключі відкотити не вийшло: їх повертає вже наступний старт, не чіпаючи файлів людини
st, f, seal, prof = fresh(); real = P._undo
def deaf(*a):
    st.get_password = lambda *x: (_ for _ in ()).throw(OSError())
    try: return real(*a)
    finally: del st.get_password
f, seal, prof = half(st, f, seal); P._undo = deaf; P.apply(f.config, seal, log); P._undo = real
f.config.set("network.routers", [{"id": "own", "url": "https://own.test"}]); f, seal, prof = machine(st); P.apply(f.config, seal, log)
check("наші ключі прибрано й тоді", {a: v for a, v in st.d.items() if a != seal._user} == MINE and f.config.get("network.routers")[0]["id"] == "own")

# відкат просувається по кроку за старт: власна робота Mozok — не «зміни людини»
st, f, seal, prof = fresh(); tg = paths.STATE / "telegram.json"
f, seal, prof = half(st, f, seal)
for held in ((paths.JOBS, tg), (tg,)):
    busy(*held); P.apply(f.config, seal, log); free(); f, seal, prof = machine(st)
P.apply(f.config, seal, log); check("відкат по кроку — перенесено", outcome(st, seal) == "перенесено")

# файл зайнятий по-справжньому (виняткове блокування Windows), і лише на другому старті: чужий він і досі, а не «змінений людиною»
if os.name == "nt":
    import ctypes
    from ctypes import wintypes as W
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = W.HANDLE; k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID, W.DWORD, W.DWORD, W.HANDLE]
    k32.CloseHandle.argtypes = [W.HANDLE]
    for held in (tg, paths.STATE / "errands.json", paths.JOBS, paths.STATE / "ha_protected.json", paths.SECRETS, paths.CONFIG, paths.PLUGINS / "mine" / "plugin.yaml"):
        for share in (0, 1):                     # 1 — читати можна, стерти ні
            st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal)
            h = k32.CreateFileW(str(held), 0x80000000, share, None, 3, 0, None)
            said = P.apply(f.config, seal, log); k32.CloseHandle(h)
            f, seal, prof = machine(st) if held != paths.CONFIG else (f, seal, prof)
            P.apply(f.config, seal, log)
            check(f"{held.name} зайнятий ({share}): {outcome(st, seal)}", said == P.WAITS and outcome(st, seal) == "перенесено")

# диск не пише весь старт (і позначити нічого), а людина тим часом налаштовує своє: лишається її, а наше йде
st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal)
Fault(1, "down", "disk").run(st, lambda: P.apply(f.config, seal, log))
f.config.set("network.routers", [{"id": "own", "url": "https://own.test"}]); (paths.STATE / "errands.json").write_text('[{"id": "моє"}]', encoding="utf-8")
f, seal, prof = machine(st); said = P.apply(f.config, seal, log)
check("диск мовчав — своє лишилось", "уже щось налаштували" in said and f.config.get("network.routers")[0]["id"] == "own" and "моє" in (paths.STATE / "errands.json").read_text(encoding="utf-8"))
check("а чуже прибрано", not f.config.get("ha.url") and not paths.JOBS.exists() and not paths.SECRETS.exists() and not tg.exists() and {a: v for a, v in st.d.items() if a != seal._user} == MINE)

# вимкнена людиною перевірка й власний плагін з тією самою назвою
for own in ("checks", "plugin", "extra"):
    st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal); busy(tg, paths.PLUGINS / "mine" / "plugin.yaml"); P.apply(f.config, seal, log); free()
    there = {"checks": paths.STATE / "checks.json", "plugin": paths.PLUGINS / "mine" / "plugin.yaml", "extra": paths.PLUGINS / "mine" / "own.py"}[own]
    there.parent.mkdir(parents=True, exist_ok=True); there.write_text("own", encoding="utf-8")
    f, seal, prof = machine(st); said = P.apply(f.config, seal, log)
    check(f"своє не затерто: {own}", "уже щось налаштували" in said and there.read_text(encoding="utf-8") == "own" and not tg.exists())

# паузи людини в jobs.json відкат не чіпає, а завдання, яке лишилось, без паузи не лишається
st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal); busy(tg); P.apply(f.config, seal, log); free()
(paths.STATE / "jobs.json").write_text('{"own": {"paused": true}}'); f, seal, prof = machine(st); P.apply(f.config, seal, log)
check("пауза людини на місці", json.loads((paths.STATE / "jobs.json").read_text())["own"] == {"paused": True})
st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal); busy(paths.JOBS); P.apply(f.config, seal, log); free()
paths.JOBS.write_text(paths.JOBS.read_text(encoding="utf-8") + "# моє\n", encoding="utf-8"); f, seal, prof = machine(st); P.apply(f.config, seal, log)
check("виправлене людиною завдання лишилось на паузі", paths.JOBS.exists() and json.loads((paths.STATE / "jobs.json").read_text())["clean"]["paused"])

# запис для відкату, змінений не через Mozok, не діє: інакше він клав би у файли будь-що
st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal); d = json.loads(PP.TRIED.read_text(encoding="utf-8"))
d["undo"]["files"]["telegram.json"]["was"] = base64.b64encode(b"evil").decode(); PP.TRIED.write_text(json.dumps(d), encoding="utf-8")
P.apply(f.config, seal, log); check("підмінений запис відкату не діє", not tg.exists() or b"evil" not in tg.read_bytes())

# недописане обривом не лишається
st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal); (paths.STATE / "telegram.json.tmp").write_text("x"); prof.cancel("ui"); f, seal, prof = machine(st); P.apply(f.config, seal, log)
check("проміжних файлів немає", outcome(st, seal) == "як було" and not list(paths.DATA.rglob("*.tmp")))

# закінчено, а файл імпорту зайнятий: наступний старт не каже «змінено не через Mozok»
st, f, seal, prof = fresh(); busy(P.STAGED); pathlib.Path.read_bytes = read_bytes; said = P.apply(f.config, seal, log); over = P.pending(); free()
check("перенесено, і файл не чекає", said.startswith("Налаштування перенесено") and P.STAGED.exists() and not over)
f, seal, prof = machine(st); check("залишок прибрано мовчки", P.apply(f.config, seal, log) is None and outcome(st, seal) == "перенесено")

# частку секунди зайнятий файл — не привід чекати перезапуску
st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal); P.PAUSES = (0, 0); busy(tg); sleep, P.time = P.time, types.SimpleNamespace(sleep=lambda s: free())
said = P.apply(f.config, seal, log); free(); P.PAUSES, P.time = (), sleep
check("відкат повторено одразу", outcome(st, seal) == "перенесено")

# «Скасувати», доки в пам'яті чужі сталі дозволи: вони не повертаються на диск
from aihome_cc.agent_gateway import Rules
RULED = {**GOOD, "rules": [{"key": "ha:lock.open", "title": "Замки", "target": ""}]}
st, f, seal, prof = fresh(False); prof.bring(base64.b64encode(PF.lock(RULED, PW)).decode(), PW, "ui", rules=True); f, seal, prof = half(st, f, seal)
rf = paths.STATE / "approval_rules.json"; had = rf.exists(); prof.cancel("ui"); still = rf.exists(); f, seal, prof = machine(st); P.apply(f.config, seal, log)
check("чужий дозвіл був на диску, скасування лишило його до перезапуску, перезапуск прибрав", had and still and not rf.exists() and outcome(st, seal) == "як було")

# мовчать і диск, і сховище саме наприкінці: «перенесено» не кажемо, доки наступний старт може взятись знову
for writes in (False, True):
    st, f, seal, prof = fresh(); macs = Seal.put_macs; Seal.put_macs = lambda *a: (_ for _ in ()).throw(OSError()); busy(P.STAGED); pathlib.Path.read_bytes = read_bytes
    if not writes: P._write = PP._write = lambda p, t: write(p, t) if p != PP.TRIED or "over" not in str(t) else (_ for _ in ()).throw(OSError())
    said = P.apply(f.config, seal, log); free(); P._write = PP._write = write; Seal.put_macs = macs; waits = P.pending()
    f.config.set("network.routers", [{"id": "r1", "type": "x", "url": "https://own.test"}]); f, seal, prof = machine(st); then = P.apply(f.config, seal, log)
    if writes: check("кінець позначено на диску — перенесене лишається", said.startswith("Налаштування перенесено") and not waits and then is None and f.config.get("ha.url") and not P.STAGED.exists())
    else: check("не позначено ніде — так і кажемо", said == P.AGAIN and waits and "вже щось налаштували" in then.replace("уже", "вже"))

# скасували, а щось тут уже своє: так і кажемо; jobs.yaml зайнятий — не «завдань немає»
st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal); f.config.set("network.routers", [{"id": "own", "type": "x", "url": "https://own.test"}]); prof.cancel("ui"); said_ = P.cancelled(); f, seal, prof = machine(st)
check("скасовано, своє лишилось", said_ and P.apply(f.config, seal, log) == P.CANCELLED_MINE and not P.cancelled() and f.config.get("network.routers")[0]["id"] == "own")
st, f, seal, prof = fresh(); paths.JOBS.write_text("jobs: []\n", encoding="utf-8"); busy(paths.JOBS); said = P.apply(f.config, seal, log); free(); check("зайнятий jobs.yaml — чекаємо", said == P.WAITS and P.pending())

# своє, що зараз не читається, — не «порожньо»
ef = paths.STATE / "errands.json"
st, f, seal, prof = fresh(); ef.write_text('[{"id": "моє"}]', encoding="utf-8"); busy(ef); said = P.apply(f.config, seal, log); free()
check("зайняте доручення людини — чекаємо", said == P.WAITS and P.pending()); check("а тоді воно важливіше", "уже щось налаштували" in P.apply(f.config, seal, log) and "моє" in ef.read_text(encoding="utf-8"))
st, f, seal, prof = fresh(); ef.write_text("[{", encoding="utf-8"); P.apply(f.config, seal, log); check("зіпсований файл людини не затирається", ef.read_text(encoding="utf-8") == "[{")
st, f, seal, prof = fresh(False); ef.write_text("[]", encoding="utf-8"); busy(ef); check("зайнятий файл — профіль не приймаємо", P.configured(f)); free(); check("порожній — приймаємо", not P.configured(f))

# ядро встигло попрацювати з чужими паузами й зробити їх копію: скасування прибирає і її
from aihome_cc.jobs import JobRegistry
st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal); JobRegistry(log); spare = paths.STATE / "jobs.last.json"; had = "clean" in spare.read_text(encoding="utf-8")
prof.cancel("ui"); f, seal, prof = machine(st); P.apply(f.config, seal, log); check("чужі паузи не вертаються з копії", had and not spare.exists() and JobRegistry(log)._st == {})

# копія з чужого файла, яку людина вже доповнила своєю, лишається на паузі
COPY = {**GOOD, "config": {**GOOD["config"], "backups": {"records": [{"id": "far", "title": "Чужа", "type": "archive", "sources": [_env.local("C:\\Home")], "dest": {"kind": "path", "path": _env.local("D:\\Copy")}, "schedule": {"daily": "03:00"}}]}}}
st, f, seal, prof = fresh(False); prof.bring(base64.b64encode(PF.lock(COPY, PW)).decode(), PW, "ui"); real = P._keys_in
def dead(*a): raise Power
P._keys_in = dead
try: P.apply(f.config, seal, log)
except Power: pass
P._keys_in = real; rows_ = f.config.get("backups.records"); f.config.set("backups.records", [*rows_, {**rows_[0], "id": "own", "dest": {"kind": "path", "path": _env.local("D:\\Own")}}]); f, seal, prof = machine(st); said = P.apply(f.config, seal, log)
paused = [k for k, v in json.loads((paths.STATE / "jobs.json").read_text()).items() if v.get("paused")]
check("чужа копія серед своїх — на паузі", "уже щось налаштували" in said and len(f.config.get("backups.records")) == 2 and any("far" in k for k in paused))

# паролі відкритим текстом не лишаються, хоч файл і був зайнятий
for how in ("кнопка", "старт"):
    st, f, seal, prof = fresh(); busy(PP.STAGED_SECRETS); first = refused(lambda: prof.cancel("ui")); free()
    prof.cancel("ui") if how == "кнопка" else P.apply(f.config, seal, log)
    check(f"файл секретів прибрано: {how}", first and not PP.STAGED_SECRETS.exists() and outcome(st, seal) == "як було")

# лишок давнього імпорту в сховищі новий не приймає за своє
st, f, seal, prof = fresh(False)
PP._write(P.KEYS, json.dumps(["router:old"])); st.d[PP.NEW + "router:old"] = "x"; st.d[PP.BEFORE + "router:old"] = "x"; st.d[PP.BEFORE + "router:r1"] = "stale"
bring((f, seal, prof)); check("залишок прибрано ще під час прийняття", not [a for a in st.d if a.startswith(PP.BEFORE) or a == PP.NEW + "router:old"])
PP._write(P.KEYS, "["); busy(P.KEYS); P._tidy(seal, log); free()
check("перелік назв не прочитався — не стираємо його", P.KEYS.exists())

print(f"{ok} ok, {fail} fail")
raise SystemExit(bool(fail))

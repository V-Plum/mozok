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

from aihome_cc import home, paths, profile as P
from aihome_cc.config import Config
from aihome_cc.seal import Seal

ok = fail = 0
log = logging.getLogger("t")
logging.disable(logging.CRITICAL)
os.fsync = lambda fd: None                       # сотні перенесень підряд: на диск вони не поспішають
P._key = lambda pw, salt: b"k" * 32
PW = "довгий пароль 1"
MINE = {"router:r1": "mine"}
MOVED = {P.HOME_TOKEN: "tok-home", P.TELEGRAM: "tok-tg", "router:r1": "tok-router"}
GOOD = {"v": 1, "secrets": dict(MOVED), "secrets_file": "mqtt_cc: tok-mqtt\n", "telegram": {"chat_id": "-1"}, "checks": ["disk"],
        "config": {"ha": {"url": "http://ha.test:8123"}, "network": {"routers": [{"id": "r1", "type": "x", "url": "https://r.test"}]}},
        "jobs": [{"id": "clean", "title": "Прибирання", "kind": "native", "command": ["x"], "daily": "04:00"}],
        "errands": [{"id": "e1", "title": "Звіт", "prompt": "зроби"}], "protected": {"patterns": ["switch.gate"], "legacy": []},
        "plugins": {"mine": {"plugin.yaml": base64.b64encode(b"id: mine\n").decode()}}}
write, unlink, read_text = P._write, pathlib.Path.unlink, pathlib.Path.read_text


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


def bring(m): return m[2].bring(base64.b64encode(P.lock(GOOD, PW)).decode(), PW, "ui")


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
        P._write = lambda p, t: self.op("write " + p.name, "disk", lambda: write(p, t))
        pathlib.Path.unlink = lambda p, *a, **k: self.op("unlink " + p.name, "disk", lambda: unlink(p, *a, **k))
        try:
            return fn()
        except (Power, P.ProfileError) as e:
            return e
        finally:
            del st.get_password, st.set_password, st.delete_password
            P._write, pathlib.Path.unlink = write, unlink


def outcome(st, seal) -> str:
    keys = {a: v for a, v in st.d.items() if a != seal._user}
    left = [a for a in keys if a.startswith((P.NEW, P.BEFORE))] + [f.name for f in (P.STAGED, P.KEYS, *P._junk()) if f.exists()]
    conf = Config(paths.CONFIG).get("ha.url") == "http://ha.test:8123"
    there = {conf, paths.JOBS.exists(), paths.SECRETS.exists(), *((paths.STATE / n).exists() for n in ("errands.json", "telegram.json", "ha_protected.json")),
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
        check(f"{what}, {mode} {only or ''}: {len(names)} операцій, {dict(seen)}", len(names) > 8 and not bad)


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
    pathlib.Path.unlink, pathlib.Path.read_text = no(unlink), no(read_text)


def free(): pathlib.Path.unlink, pathlib.Path.read_text = unlink, read_text


def refused(fn):
    try:
        fn()
    except P.ProfileError as e:
        return "Спробуйте ще раз" in str(e)
    return False


# запис про обірвану спробу не прочитався — це не «відкочувати нічого»
st, f, seal, prof = fresh(); f, seal, prof = half(st, f, seal)
busy(P.TRIED); said = P.apply(f.config, seal, log); gone = refused(lambda: prof.cancel("ui")); free()
check("запис зайнятий — чекаємо", said == P.WAITS and gone and P.pending())
st.get_password = lambda *a: (_ for _ in ()).throw(OSError())
check("сховище мовчить — «скасовано» не кажемо", refused(lambda: prof.cancel("ui")) and P.pending()); del st.get_password
prof.cancel("ui"); check("звільнилось — як було", outcome(st, seal) == "як було")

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

# паролі відкритим текстом не лишаються, хоч файл і був зайнятий
for how in ("кнопка", "старт"):
    st, f, seal, prof = fresh(); busy(P.STAGED_SECRETS); first = refused(lambda: prof.cancel("ui")); free()
    prof.cancel("ui") if how == "кнопка" else P.apply(f.config, seal, log)
    check(f"файл секретів прибрано: {how}", first and not P.STAGED_SECRETS.exists() and outcome(st, seal) == "як було")

# лишок давнього імпорту в сховищі новий не приймає за своє
st, f, seal, prof = fresh(False)
P._write(P.KEYS, json.dumps(["router:old"])); st.d[P.NEW + "router:old"] = "x"; st.d[P.BEFORE + "router:old"] = "x"; st.d[P.BEFORE + "router:r1"] = "stale"
bring((f, seal, prof)); check("залишок прибрано ще під час прийняття", not [a for a in st.d if a.startswith(P.BEFORE) or a == P.NEW + "router:old"])
P._write(P.KEYS, "["); busy(P.KEYS); P._tidy(seal, log); free()
check("перелік назв не прочитався — не стираємо його", P.KEYS.exists())

print(f"{ok} ok, {fail} fail")
raise SystemExit(bool(fail))

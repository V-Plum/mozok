"""Чи придатний сервер Linux для агентів (AH-317): процесор, пам'ять, пісочниця — і як майстер показує це."""
import json, types
import _env  # noqa: F401
from aihome_cc import i18n, onboarding as o, setup_agent as sa, setup_linux as sl, setup_preflight as pf

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1; print("  ok ", name)
    else: fail += 1; print("FAIL", name, extra)

GB = 1 << 20                                 # /proc/meminfo — у КіБ
def read(flags="fpu sse4_2 avx avx2", total=8 * GB):
    def f(p):
        if p == "/proc/cpuinfo": return f"processor\t: 0\nflags\t\t: {flags}\n" if flags is not None else "processor\t: 0\nFeatures\t: fp asimd\n"
        if total is None: raise OSError("no")
        return f"MemTotal: {total} kB\nMemAvailable: {total // 2} kB\n"
    return f
def pc(arch="x86_64", **k): return sl.computer(read(**k), arch)

d = pc(); check("a usual computer", d == {"state": "ok", "detail": "Підходить для агентів, пам'яті 8,0 ГБ"}, d)
d = pc(flags="fpu sse4_2"); check("no AVX", d == {"state": "warn", "detail": sl.NO_AVX}, d)
d = pc(flags="fpu avx512f"); check("a look-alike flag is not AVX", d["state"] == "warn", d)
d = pc(arch="aarch64", flags=None); check("ARM is not asked about AVX", d["state"] == "ok", d)
d = pc(flags=None); check("an unreadable processor is not blamed", d["state"] == "ok", d)
d = pc(total=2 * GB); check("little memory", d["state"] == "warn" and "2,0 ГБ" in d["detail"] and "note" not in d, d)
d = pc(total=3900000); check("four gigabytes as the system counts them are enough", d["state"] == "ok", d)
d = pc(flags="sse", total=GB); check("both troubles are said", d["detail"] == sl.NO_AVX and "1,0 ГБ" in d["note"], d)
d = pc(total=None); check("nothing known, nothing claimed", d["state"] == "info", d)

calls = []
def run(code):
    def f(argv, text, sec):
        calls.append(argv)
        if code is None: raise OSError("down")
        return code, "", "bwrap: setting up uid map: Permission denied\x07\nmore" if code else ""
    return f
check("no bubblewrap: the agents' service is not bothered", sl.sandbox(run(0), lambda: False) == {"state": "warn", "detail": sl.NO_BWRAP} and not calls)
check("it works", sl.sandbox(run(0), lambda: True)["state"] == "ok" and calls[-1][0] == sl.BWRAP)
check("it is shut by the system", sl.sandbox(run(1), lambda: True) == {"state": "warn", "detail": sl.SHUT_BWRAP, "note": "bwrap: setting up uid map: Permission denied"})
check("the service is silent: nothing is said about the sandbox", sl.sandbox(run(None), lambda: True) == {"state": "info", "detail": sl.DOWN})

# ---- майстер ----
place = types.SimpleNamespace(run=run(0))
def wizard(where, off=False):
    w = o.Onboarding.__new__(o.Onboarding)
    w._place, w._no_agents = lambda: where, lambda: off
    w._login = lambda *a: {"installed": True, "signed_in": False, "plan": ""}
    w._codex = lambda: {"installed": False, "signed_in": False}
    for p in pf.PREFLIGHT: setattr(w, "_pf_" + p, lambda p=p: {"state": "ok", "detail": p})
    return w
ids = lambda w: [x["id"] for x in w.preflight()["items"]]
check("with the agents' service the computer and the sandbox come first", ids(wizard(place))[:3] == ["machine", "sandbox", "agent"], ids(wizard(place)))
check("without it they are not shown", not {"machine", "sandbox"} & set(ids(wizard(None))))
check("nor with the agents off", not {"machine", "sandbox", "agent"} & set(ids(wizard(place, off=True))))
check("signing in by a link is told to the page", wizard(place)._agent().get("by_link") is True and "by_link" not in wizard(None)._agent())
asked = []
w = wizard(place); w.facade = types.SimpleNamespace(assistant=types.SimpleNamespace(step=lambda *a: asked.append(a) or {"state": "todo", "detail": "x", "missing": []}))
check("the assistant is offered here too, and is told who is signed in", w._assistant()["state"] == "todo" and asked == [(False, False)], asked)
w._codex = lambda: {"installed": True, "signed_in": True}; w._assistant()
check("…Codex counts", asked[-1] == (False, True), asked)
login, none = {"installed": True, "signed_in": False}, {"installed": False, "signed_in": False}
a, b = sa.preflight(login, none, True), sa.preflight(login, none)
check("and in the words of the check", "посилання" in a["detail"] and "посилання" not in b["detail"] and a["fix"] == b["fix"], [a, b])

for x in (sl.NO_AVX, sl.NO_BWRAP, sl.SHUT_BWRAP, sl.DOWN, a["detail"], pc()["detail"], pc(total=2 * GB)["detail"], "Працює: команди Codex ізольовано", "Комп'ютер", "Пісочниця агентів"):
    check("has English: " + x[:36], i18n.tr(x, "en") != x)
print(f"{ok} ok, {fail} fail"); raise SystemExit(1 if fail else 0)

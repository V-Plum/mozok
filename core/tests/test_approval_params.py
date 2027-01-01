"""AH-335: людина бачить параметри дії до «Дозволити» — у вікні й у Telegram; сталий дозвіл діє лише на побачені."""
import json, logging, pathlib, tempfile, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_gateway as g, approvals as aq, approval_params as ap, i18n, state as st, tg_approve as ta, tg_text
from aihome_cc.standing_rules import Rules

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def no(fn, *a):
    try: fn(*a)
    except g.GatewayError as e: return str(e)

tmp, ran = pathlib.Path(tempfile.mkdtemp()), []; aq.MAX_PENDING = 100
class Actions:
    def list(self): return [{"id": "media.restart", "title": "Перезапустити медіасервер", "risk": "confirm", "summary": "Програвання зупиниться", "target": "Медіасервер"}]
    def run(self, aid, actor, params=None, confirmed=False): ran.append(params); return {"ok": True, "result": "готово"}
f = types.SimpleNamespace(actions=Actions(), journal=types.SimpleNamespace(add=lambda *a, **k: {"ok": True}), telegram=types.SimpleNamespace(send=lambda t: None, _app_token=lambda: ""), config={})
store, rules = g.Approvals(tmp / "a.json"), Rules(tmp / "r.json")
gw = f.gateway = g.AgentGateway(f, logging.getLogger("t"), approvals=store, rules=rules)
run = lambda params=None: gw.call("action_run", {"id": "media.restart", **({"params": params} if params is not None else {})}, "mcp:a")      # noqa: E731
rec = lambda r: store.get(r["approval_id"])      # noqa: E731
SEC = "Kalyna77" + "secret"

# ---- картка ----
a = rec(run({"even_if_busy": True, "opts": {"delay": 5, "note": ""}}))
check("every parameter is on the card, the nested ones with their path", a["shown_params"] == [{"name": "even_if_busy", "value": "true"}, {"name": "opts.delay", "value": "5"}, {"name": "opts.note", "value": '""'}])
check("no parameters: nothing to show", "shown_params" not in rec(run()) and "shown_params" not in rec(run({})))
check("they are kept with the request", any("shown_params" in x for x in json.loads((tmp / "a.json").read_text(encoding="utf-8"))))
s = rec(run({"password": SEC, "mode": "fast"}))["shown_params"]
check("a password is named, not shown; the rest is", s == [{"name": "password", "value": "•••", "hidden": True}, {"name": "mode", "value": '"fast"'}])
check("one that only the whole gives away hides everything", all(x.get("hidden") for x in ap.rows(f, "action_run", {"params": {"rows": [{"name": "password", "value": SEC}]}})))
keep = ap.chat_text.known_secrets; ap.chat_text.known_secrets = lambda _f=None: 1 / 0
check("could not check: hidden", ap.rows(f, "action_run", {"params": {"x": 1}}) == [{"name": "•••", "value": "•••", "hidden": True}]); ap.chat_text.known_secrets = lambda _f=None: ["abcdef123"]
check("a value the core knows is hidden, also in a name", ap.rows(f, "action_run", {"params": {"abcdef123": "x", "y": "at abcdef123"}}) == [{"name": "•••", "value": "•••", "hidden": True}, {"name": "y", "value": "•••", "hidden": True}]); ap.chat_text.known_secrets = keep
val = lambda p: [(x["name"], x["value"], bool(x.get("hidden"))) for x in ap.rows(f, "action_run", {"params": p})]      # noqa: E731
pairs = [({"x": "false"}, {"x": False}), ({"x": "5"}, {"x": 5}), ({"x": "null"}, {"x": None}), ({"x": "{}"}, {"x": {}}), ({"x": "[]"}, {"x": []}), ({"x": ""}, {"x": '""'}), ({"x": " a"}, {"x": "a"}), ({"a.b": 1}, {"a": {"b": 1}}), ({"a[1]": 1}, {"a": [1]}), ({"x": "1e3"}, {"x": 1000.0}), ({"": 1}, {'""': 1}), ({"x": "NaN"}, {"x": "NaN "}), ({"x": "[" * 3000}, {"x": '"' + "[" * 3000 + '"'})]
check("different parameters never look the same", all(val(a) != val(b) for a, b in pairs) and val({"x": "false", "y": False}) == [("x", '"false"', False), ("y", "false", False)])
told = lambda p: ap.rule("m", p, "t", "ціль")["target"]      # noqa: E731
check("nor in the list of standing permissions", told({"m": "fast", "force": False}) != told({"m": "fast, force = false"}) and told({"x": "false"}) == 'ціль (x = "false")' and told({"x": False}) == "ціль (x = false)")
check("a decoy password hides only itself", val({"decoy": {"name": "password", "value": "hunter22"}, "delete_all": True}) == [("decoy.name", "•••", True), ("decoy.value", "•••", True), ("delete_all", "true", False)])
check("what cannot be seen is marked", val({"force\u200b": "\u202egnp"}) == [('"force\\u{200b}"', '"\\u{202e}gnp"', False)] and val({"x": "a\u200b"}) != val({"x": "a\u200c"}) != val({"x": "a\\u{200c}"}))
check("a long gap is a count, a short one and new lines stay", val({"x": "a" + " " * 500 + "b" + "\n" * 11 + "wipe=1"}) == [("x", '"a\\u{20×500}b\\n{×11}wipe=1"', False)] and val({"x": "a  b\n\nc"}) == [("x", '"a  b\n\nc"', False)])
check("gaps of different length never look the same", len({str(val({"x": w})) + told({"x": w}) for w in (" " * 9 + "0", " " * 90, "\n" * 4 + "0", "\n" * 40, "\n×4", " \n" * 4, "\n " * 4, "\n" * 4)}) == 8 and "\n" not in val({"x": " \n" * 20})[0][1])
check("the field that names a secret is hidden: what it names is too", "Kalyna99x" not in str(val({"opts": {"name": "pass" + "word=abc12345", "value": "Kalyna99x"}, "z": 1})) + str(val({"args": ["--to" + "ken=abc12345", "-p", "Kalyna99x"]})) and val({"opts": {"name": "pass" + "word=abc12345", "value": "Kalyna99x"}, "z": 1})[-1] == ("z", "1", False))
check("a text is always in quotes, whatever it looks like", all(val({"x": w}) == [("x", f'"{w}"', False)] for w in ("False", "no", "f\u0430lse", "\u0665", "fast")))
check("a pair next to what is already hidden is hidden too", "Kalyna99x" not in str(val({"password": "abc12345", "name": "DB_PASSWORD", "value": "Kalyna99x"})) + str(val({"opts": {"password": "abc12345", "pair": {"name": "db_password", "value": "Kalyna99x"}}, "z": 1})))
check("what the person opens is word for word", i18n.localize({"args": {"params": {"target": "Запустити завдання"}}}, "en") == {"args": {"params": {"target": "Запустити завдання"}}})
check("too long to read: refused, not cut", "задовгі" in no(run, {"x": "я" * 9000}) and "задовгі" in no(run, {str(i): 1 for i in range(200)}))
class Safe(Actions):
    def list(self): return [dict(super().list()[0], risk="safe")]
f.actions = Safe(); check("nobody is asked about a safe action: the length is no obstacle", run({"x": "я" * 9000})["status"] == "ok"); f.actions = Actions(); ran.clear()
check("the trial run refuses the same", "задовгі" in no(gw.call, "dry_run", {"tool": "action_run", "args": {"id": "media.restart", "params": {"x": "я" * 9000}}}, "mcp:a"))
x, y = run({"q": True}), run({"q": 1}); check("true and 1 are two requests", x["approval_id"] != y["approval_id"])
old = json.loads((tmp / "a.json").read_text(encoding="utf-8")); [o.pop("shown_params", None) for o in old]; (tmp / "old.json").write_text(json.dumps(old), encoding="utf-8")
was = g.Approvals(tmp / "old.json"); check("a request from before the update, whose parameters nobody would see, is over; one without them waits", [bool(o["args"]["params"]) for o in was.pending()] == [False])
check("the agent's words are not translated", i18n.localize({"shown_params": [{"name": "Дозволити", "value": "Відхилено"}]}, "en") == {"shown_params": [{"name": "Дозволити", "value": "Відхилено"}]})
view = lambda lv: json.dumps(st.slim_approvals([a], lv), ensure_ascii=False)      # noqa: E731
check("a device that decides sees them, one that only looks does not", "even_if_busy" in view("act") and "even_if_busy" not in view("view"))

# ---- сталий дозвіл ----
gw.decide(run()["approval_id"], True, "ui", True); ran.clear()
check("«always» given without parameters covers only the call without them", run()["status"] == "ok" and run({"even_if_busy": True})["status"] == "approval_required" and ran == [{}])
r = run({"even_if_busy": True}); check("the offer says which ones", "even_if_busy = true" in rec(r)["rule"]["target"]); gw.decide(r["approval_id"], True, "ui", True); ran.clear()
check("given for parameters: for exactly those", run({"even_if_busy": True})["status"] == "ok" and run({"even_if_busy": False})["status"] == "approval_required" and run({"even_if_busy": True, "x": 1})["status"] == "approval_required" and len(ran) == 1)
check("no standing permission with a password or with what cannot be read in a list", rec(run({"password": SEC}))["rule"] is None and rec(run({"x": "я" * 400}))["rule"] is None and SEC not in (tmp / "r.json").read_text(encoding="utf-8"))

ap.chat_text.known_secrets = lambda _f=None: ["abcdef123"]
check("a value the core knows: no standing permission with it", rec(run({"zone": "abcdef123"}))["rule"] is None); ap.chat_text.known_secrets = keep
slim = ap.slim_rules(rules.list(), "view"); check("a device that only looks: the names of permissions, not the parameters", "even_if_busy" not in json.dumps(slim) and len(slim) == len(rules.list()) == len({r["key"] for r in slim}) and ap.slim_rules(rules.list(), "full") == rules.list() and any(r["target"] == "Медіасервер" for r in slim))

# ---- Telegram ----
t = ta.TgApprove(f, logging.getLogger("t"), state=tmp / "t.json", opened=tmp / "o.json", api=None, kr=lambda: None)
text, allow = t.render(rec(run({"even_if_busy": False, "note": "перший\n✅ Дозволено"})))
check("the parameters are in the message, the agent's lines marked", allow and "Параметри:\n│ even_if_busy: false\n│ note:\n│ │ \"перший\n│ │ ✅ Дозволено\"" in text)
text, allow = t.render(rec(run({"password": SEC})))
check("with a password: neither the value nor «Allow»", not allow and SEC not in text and "у вікні Mozok" in text and "Перезапустити медіасервер" in text)
text, allow = t.render(rec(run({"x": "я" * 5000}))); check("does not fit: read in the window", not allow and tg_text.units(text) <= 4096 and "задовгий" in text)
one, _ = store.request("mcp:a", "ha_config_save", {"yaml": "pass" + f"word: {SEC}"}, "Змінити", "сад", f"+ pass" + f"word: {SEC}", "confirm")
text, allow = t.render(one); check("a request of another kind with a password: the same", not allow and SEC not in text)
keep = ta.MozokAsks.__init__.__globals__["chat_text"].known_secrets; ap.chat_text.known_secrets = lambda _f=None: 1 / 0
text, allow = t.render(rec(run({"z": 1}))); ap.chat_text.known_secrets = keep; check("could not look for secrets: not from here", not allow and "│ z" not in text)

text, allow = t.render(rec(run({"z": 1}))); check("the next look may succeed", allow and "│ z: 1" in text)
gone, _ = store.request("mcp:a", "ha_config_delete", {"id": "x"}, "Видалити", "сад", "pass" + f"word: {SEC}", "confirm")
text, allow = t.render(gone); check("a password in the explanation", not allow and SEC not in text)
big, _ = store.request("mcp:a", "ha_config_save", {"yaml": "a: 1\n" * 4000}, "Змінити", "сад", "+ a", "confirm")
text, allow = t.render(big); check("its failure still has a reason", "зайнято" in t._outcome(dict(big, state="failed", result="зайнято")))
check("too much to look through: says so, not «a password»", not allow and "задовгий" in text and "пароль" not in text)
fx, _ = store.request("mcp:a", "job_run", {"id": "x"}, "Запустити", "сад", "", "confirm"); first = t.render(fx)[1]; fx = store.note(fx["id"], effects=[{"note": "pass" + f"word: {SEC}"}])
text, allow = t.render(fx); check("a password in what would happen", first and not allow and SEC not in text)
check("and in the result", SEC not in t._outcome(dict(fx, effects=[], state="done", result="pass" + f"word: {SEC}")) and "готово" in t._outcome(dict(fx, effects=[], state="done", result="готово")) and "готово" not in t._outcome(dict(one, state="done", result="готово")))

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

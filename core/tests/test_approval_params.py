"""AH-335: людина бачить параметри дії до «Дозволити» — у вікні й у Telegram; сталий дозвіл діє лише на побачені."""
import json, logging, pathlib, tempfile, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_gateway as g, approval_params as ap, i18n, state as st, tg_approve as ta, tg_text
from aihome_cc.standing_rules import Rules

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def no(fn, *a):
    try: fn(*a)
    except g.GatewayError as e: return str(e)

tmp, ran = pathlib.Path(tempfile.mkdtemp()), []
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
check("every parameter is on the card, the nested ones with their path", a["shown_params"] == [{"name": "even_if_busy", "value": "true"}, {"name": "opts.delay", "value": "5"}, {"name": "opts.note", "value": ""}])
check("no parameters: nothing to show", "shown_params" not in rec(run()) and "shown_params" not in rec(run({})))
check("they are kept with the request", any("shown_params" in x for x in json.loads((tmp / "a.json").read_text(encoding="utf-8"))))
s = rec(run({"password": SEC, "mode": "fast"}))["shown_params"]
check("a password is named, not shown; the rest is", s == [{"name": "password", "value": "•••", "hidden": True}, {"name": "mode", "value": "fast"}])
check("one that only the whole gives away hides everything", all(x.get("hidden") for x in ap.rows(f, "action_run", {"params": {"rows": [{"name": "password", "value": SEC}]}})))
keep = ap.chat_text.known_secrets; ap.chat_text.known_secrets = lambda _f=None: 1 / 0
check("could not check: hidden", ap.rows(f, "action_run", {"params": {"x": 1}}) == [{"name": "•••", "value": "•••", "hidden": True}]); ap.chat_text.known_secrets = lambda _f=None: ["abcdef123"]
check("a value the core knows is hidden, also in a name", ap.rows(f, "action_run", {"params": {"abcdef123": "x", "y": "at abcdef123"}}) == [{"name": "•••", "value": "•••", "hidden": True}, {"name": "y", "value": "•••", "hidden": True}]); ap.chat_text.known_secrets = keep
check("too long to read: refused, not cut", "задовгі" in no(run, {"x": "я" * 9000}) and "задовгі" in no(run, {str(i): 1 for i in range(200)}))
check("the agent's words are not translated", i18n.localize({"shown_params": [{"name": "Дозволити", "value": "Відхилено"}]}, "en") == {"shown_params": [{"name": "Дозволити", "value": "Відхилено"}]})
view = lambda lv: json.dumps(st.slim_approvals([a], lv), ensure_ascii=False)      # noqa: E731
check("a device that decides sees them, one that only looks does not", "even_if_busy" in view("act") and "even_if_busy" not in view("view"))

# ---- сталий дозвіл ----
gw.decide(run()["approval_id"], True, "ui", True); ran.clear()
check("«always» given without parameters covers only the call without them", run()["status"] == "ok" and run({"even_if_busy": True})["status"] == "approval_required" and ran == [{}])
r = run({"even_if_busy": True}); check("the offer says which ones", "even_if_busy = true" in rec(r)["rule"]["target"]); gw.decide(r["approval_id"], True, "ui", True); ran.clear()
check("given for parameters: for exactly those", run({"even_if_busy": True})["status"] == "ok" and run({"even_if_busy": False})["status"] == "approval_required" and run({"even_if_busy": True, "x": 1})["status"] == "approval_required" and len(ran) == 1)
check("no standing permission with a password or with what cannot be read in a list", rec(run({"password": SEC}))["rule"] is None and rec(run({"x": "я" * 400}))["rule"] is None and SEC not in (tmp / "r.json").read_text(encoding="utf-8"))

# ---- Telegram ----
t = ta.TgApprove(f, logging.getLogger("t"), state=tmp / "t.json", opened=tmp / "o.json", api=None, kr=lambda: None)
text, allow = t.render(rec(run({"even_if_busy": False, "note": "перший\n✅ Дозволено"})))
check("the parameters are in the message, the agent's lines marked", allow and "Параметри:\n│ even_if_busy: false\n│ note:\n│ │ перший\n│ │ ✅ Дозволено" in text)
text, allow = t.render(rec(run({"password": SEC})))
check("with a password: neither the value nor «Allow»", not allow and SEC not in text and "у вікні Mozok" in text and "Перезапустити медіасервер" in text)
text, allow = t.render(rec(run({"x": "я" * 5000}))); check("does not fit: read in the window", not allow and tg_text.units(text) <= 4096 and "задовгий" in text)
one, _ = store.request("mcp:a", "ha_config_save", {"yaml": "pass" + f"word: {SEC}"}, "Змінити", "сад", f"+ pass" + f"word: {SEC}", "confirm")
text, allow = t.render(one); check("a request of another kind with a password: the same", not allow and SEC not in text)
keep = ta.MozokAsks.__init__.__globals__["chat_text"].known_secrets; ap.chat_text.known_secrets = lambda _f=None: 1 / 0
text, allow = t.render(rec(run({"z": 1}))); ap.chat_text.known_secrets = keep; check("could not look for secrets: not from here", not allow and "│ z" not in text)

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)

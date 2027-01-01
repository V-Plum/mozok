"""Вікно ставить лише ту версію, яку людина бачила в діалозі (AH-340)."""
import types
import _env  # noqa: F401 — ізольована тека даних
from starlette.applications import Starlette
from starlette.testclient import TestClient
from aihome_cc.adapters import http_home

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

started, now = [], {"to": "2", "ask": "click"}
ops = types.SimpleNamespace(plan_update=lambda e: {"op": "update", "kind": "core", "risk": "dangerous", "title": "Оновити", "target": "Core", "name": "Core", **now},
                            plan_restart=lambda k, t="": {"op": "restart", "kind": k, "risk": "confirm", "ask": "click", "title": "Перезапустити", "target": "Core", "name": "Core"},
                            start=lambda plan, by: started.append(plan.get("to")), describe=lambda: {"runs": []})
g = types.SimpleNamespace(_body=None, _chat_err=None, deny=None, features=None, lan=False, lang_of=lambda r: "uk", level_of=None, v1=lambda fn, *_a: fn)
async def who(scope, receive, send):
    if scope["type"] == "http": scope.setdefault("state", {})["actor"] = "ui"
    await app(scope, receive, send)
app = Starlette(routes=http_home.routes(types.SimpleNamespace(ops=ops), g)); c = TestClient(who)
op = lambda **b: c.post("/api/v1/ops", json=b)      # noqa: E731

plan = op(update="update.core").json()["plan"]; check("the plan names the version", plan["to"] == "2" and started == [])
now["to"] = "3"; r = op(update="update.core", confirmed=True, confirm="Core", to=plan["to"])
check("a newer one came out while the dialog was open: nothing starts, the new plan is back", r.status_code == 409 and r.json()["plan"]["to"] == "3" and "3" in r.json()["error"] and started == [])
check("an old page names no version: asked again", op(update="update.core", confirmed=True).status_code == 409 and started == [])
check("the version the person saw is installed", op(update="update.core", confirmed=True, to="3").status_code == 200 and started == ["3"])
now["ask"] = "type"; check("the same where the name is typed", op(update="update.core", confirm="Core", to="2").status_code == 409 and op(update="update.core", confirm="Core", to="3").status_code == 200 and started == ["3", "3"])
check("a restart has no version", op(restart="core", confirmed=True).status_code == 200 and started[-1] is None)
print(f"{ok} ok, {fail} fail"); raise SystemExit(1 if fail else 0)

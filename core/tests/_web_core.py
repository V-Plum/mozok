"""Заглушка ядра для тестів доступу з мережі й вікна: стільки, скільки треба маршрутам, без самого ядра."""
import logging
import types as _t
from aihome_cc.adapters import http_api

now = [1000.0]
log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
H = {"Authorization": "Bearer " + "SHELLTOKEN" * 4}

class J:
    def __init__(s): s.rows = []
    def add(s, *a, **k): s.rows.append(a)
    def tail(s, n): return []
class Acts:
    def list(s): return [{"id": "a.safe", "risk": "safe"}, {"id": "a.danger", "risk": "dangerous"}]
    def run(s, aid, actor, params, confirmed):
        if aid != "a.safe" and not confirmed:      # як справжній реєстр: усе, крім безпечного, — лише з підтвердженням
            raise PermissionError("потрібне підтвердження")
        return {"ok": True, "result": "зроблено", "actor": actor}
class Jobs:
    def list(s): return [{"id": "j1", "title": "J", "risk": "safe"}, {"id": "boom", "title": "B", "risk": "dangerous"}]
    def run_now(s, j): return "ok"
    def set_paused(s, j, p): pass
    def log_tail(s, j, n): return "log"
class Tg:
    def describe(s): return {"secret_tail": "…abcd"}
class F: pass
class Ops:
    """План каже, як питати людину (ask); що саме запущено — у started."""
    started = []
    def plan_update(self, eid):
        return {"op": "update", "kind": "core" if eid == "update.core" else "software", "risk": "dangerous" if eid == "update.core" else "confirm",
                "ask": "click", "title": "Оновити", "target": eid, "name": eid}
    def plan_restart(self, kind, target=""):
        if kind == "legacy":                # план без поля ask: небезпечний — лише з назвою
            return {"op": "restart", "kind": "host", "risk": "dangerous", "title": "x", "target": "стара ціль", "name": "x"}
        ask = {"addon": "none", "entry": "none", "core": "click", "host": "type", "pc": "type"}[kind]
        name = {"host": "хост Home Assistant", "pc": "цей комп'ютер"}.get(kind, target or kind)
        return {"op": "restart", "kind": kind, "risk": "dangerous" if ask == "type" else "confirm", "ask": ask, "title": "Перезапустити", "target": name, "name": name}
    def start(self, plan, by): self.started.append((plan["kind"], plan["target"], by))
    def describe(self): return {"current": None, "runs": []}
class Net:
    """Мережа: що саме просили позначити — у marks."""
    marks = []
    def ignore(self, client, on, comment, actor):
        from aihome_cc.network_error import NetError
        if client == "nobody": raise NetError("Такого пристрою в мережі не знайдено.")
        self.marks.append((client, on, comment, actor)); return {"id": client, "name": "Телевізор", "comment": comment}
    def describe(self): return {"routers": [], "trouble": [], "ignored": [{"id": m[0]} for m in self.marks if m[1]]}
decided = []
class GW:
    def decide(self, rid, approve, by, always=False, minutes=None):
        decided.append((rid, approve, always, minutes)); return {"id": rid, "ok": True, "state": "done", **({"tool": "agent_send", "args": {"text": "секретний текст"}} if rid == "a1" else {"tool": "ha_call", "args": {"entity": "light.x"}})}
    approvals = _t.SimpleNamespace(get=lambda rid: {"a1": {"id": "a1", "tool": "agent_send"}, "a2": {"id": "a2", "tool": "ha_call"}}[rid])
    def describe(self):
        return {"pending": [{"id": "a1", "tool": "agent_send", "title": "Написати сесії", "args": {"text": "секретний текст"}, "summary": "секретний текст"},
                            {"id": "a2", "tool": "ha_call", "title": "Увімкнути", "args": {"entity": "light.x"}, "summary": "світло"}], "recent": [], "rules": []}

def fake(w):
    """Ядро, яким його бачать маршрути; w — доступ із мережі."""
    f = F(); f.web = w; f.journal = J(); f.actions = Acts(); f.jobs = Jobs(); f.telegram = Tg(); f.ops = Ops(); f.network = Net()
    f.set_mute = lambda m: None; f.telemetry = lambda: {}
    http_api.state_mod.build = lambda fac: {"state": "ok", "problems": 0, "mute": {"active": False}, "at": 1}
    return f

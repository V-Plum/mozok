"""Профіль дому (AH-159): адреса, перевірка токена, вид установки, загальний вартовий — на підробленому Home Assistant."""
import http.server, json, threading, time, types, urllib.error
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import generic_watch as gw, home as h, paths
from aihome_cc.checks import CheckRegistry
from aihome_cc.config import Config
from aihome_cc.engines.watchdog_engine import WatchdogEngine

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refused(fn, *a, part=""):
    try: fn(*a); return False
    except h.HomeError as e: return part in str(e)

# ---- адреса ----
for src, want in (("ha.local", "http://ha.local:8123"), ("192.168.1.5:9000", "http://192.168.1.5:9000"), (" https://ha.example/lovelace/0 ", "https://ha.example"),
                  ("http://ha.local:8123/", "http://ha.local:8123"), ("[fd00::1]:8123", "http://[fd00::1]:8123")):
    check(f"url {src}", h.clean_url(src) == want)
check("bad urls refused", all(refused(h.clean_url, x) for x in ("", "ftp://x", "http://", "a b", "http://user:pw@ha", "http://ha:99999999")))

# ---- підроблений HA ----
TOKEN, SEEN, POSTS = "good-token", [], []
ENTRIES = [{"entry_id": "e1", "domain": "met", "title": "Погода", "state": "loaded", "disabled_by": None},
           {"entry_id": "e2", "domain": "tuya", "title": "Tuya", "state": "setup_error", "reason": "auth", "disabled_by": None},
           {"entry_id": "e3", "domain": "x", "title": "X", "state": "setup_retry", "disabled_by": "user"}]
STATES = [{"entity_id": "sensor.backup_last_successful_automatic_backup", "state": "2026-01-01T00:00:00+00:00", "attributes": {}}]
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj, **hd):
        b = json.dumps(obj).encode(); self.send_response(code)
        for k, v in hd.items(): self.send_header(k, v)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        SEEN.append((self.path, self.headers.get("Authorization")))
        if self.server.mode == "redirect": return self._send(302, {}, Location=self.server.to + self.path)
        if self.server.mode == "other": return self._send(200, {"hello": 1})
        if self.headers.get("Authorization") != "Bearer " + TOKEN: return self._send(401, {})
        self._send(200, {"/api/config": {"version": "2026.12.3", "components": self.server.comps, "location_name": "Дім"}, "/api/": {"message": "ok"},
                         "/api/config/config_entries/entry": ENTRIES, "/api/states": STATES}.get(self.path, {}))
    def do_POST(self):
        POSTS.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"]))))); self._send(200, [])
def serve(mode="ha", comps=("hassio",), to=""):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); s.mode, s.comps, s.to = mode, list(comps), to
    threading.Thread(target=s.serve_forever, daemon=True).start(); return s, f"http://127.0.0.1:{s.server_port}"
ha, U = serve()
WS = {"kind": "Home Assistant Container", "admin": True}
real_ws = h.ws_call
h.ws_call = lambda url, tok, *c, timeout=20: [{"is_admin": WS["admin"]}, {"data": {"homeassistant": {"info": {"installation_type": WS["kind"]}}}}][:len(c)]

p = h.probe(U, TOKEN)
check("probe: version, kind, admin", p["version"] == "2026.12.3" and p["kind"] == "container" and p["admin"] is True and p["name"] == "Дім" and not p["old"])
check("probe: bad token", refused(h.probe, U, "nope", part="не прийняв токен"))
check("probe: token with line break or cyrillic is a clear refusal", refused(h.probe, U, "токен", part="зайві символи"))
other, U2 = serve("other"); check("probe: another service", refused(h.probe, U2, TOKEN, part="не Home Assistant"))
other.shutdown(); other.server_close(); check("probe: nobody there", refused(h.probe, U2, TOKEN, part="ніхто не відповідає"))
SEEN.clear(); red, U3 = serve("redirect", to=U)
check("probe: redirect refused", refused(h.probe, U3, TOKEN, part="переспрямовує") and len(SEEN) == 1)

# ---- збереження ----
class KR:
    d = {}
    def get_password(self, s, a): return self.d.get((s, a))
    def set_password(self, s, a, v): self.d[(s, a)] = v
    def delete_password(self, s, a): del self.d[(s, a)]
cfg = Config(paths.CONFIG); link = h.Link("MozokTest", KR); link.bind(cfg)
check("clean start: not configured", not link.configured() and link.url() == "" and link.describe()["configured"] is False)
check("request before setup → clear text", refused(link.request, "GET", "/api/", part="ще не під'єднано"))
check("first connect needs a token", refused(link.connect, U, None, part="потрібен новий вхід"))
check("bad token is not saved", refused(link.connect, U, "nope") and not KR.d and not cfg.get("ha.url"))
link.connect(U + "/lovelace", " " + TOKEN + "\n")
check("connected and saved", link.configured() and cfg.get("ha.url") == U and cfg.get("ha.kind") == "container")
check("token never reaches config or describe", TOKEN not in paths.CONFIG.read_text(encoding="utf-8") and TOKEN not in json.dumps(link.describe()))
check("container has no supervisor", link.supervisor() is False)
SEEN.clear(); ha2, U4 = serve()
check("saved token is not sent to a new address", refused(link.connect, U4, None, part="потрібен новий вхід") and not SEEN)
check("same address without a token keeps the saved one", link.connect(U, None)["version"] == "2026.12.3")
fresh = h.Link("MozokTest", KR); check("another process reads the address from the file", fresh.url() == U and fresh.token() == TOKEN)
WS["kind"] = "Home Assistant OS"; link.refresh(); check("refresh picks the new kind", link.supervisor() and link.describe()["kind_title"] == "Home Assistant OS")

# ---- загальний вартовий ----
gw.link = link; h.link._config = None
check("integration failures, disabled skipped", [k for k, _ in gw.get_config_entry_failures()] == ["integration:e2"])
check("old backup noticed", gw.check_ha_backup()[0][0] == "ha_backup:old")
STATES.clear(); link._states = None; check("no backup sensor → silent", gw.check_ha_backup() == [])
gw.set_quiet("ha", time.time() + 60); check("quiet window", gw.in_maintenance("ha_until") and not gw.in_maintenance("self_until"))
gw.set_quiet("ha", 0); check("quiet window over", not gw.in_maintenance("ha_until"))
gw.telegram = types.SimpleNamespace(creds=lambda: (None, None, "none"), send=lambda t: POSTS.append(("tg", t)))
gw.ha_notify("текст"); check("no Telegram → notification inside HA", POSTS[-1][0].endswith("persistent_notification/create") and POSTS[-1][1]["message"] == "текст")
gw.telegram.creds = lambda: ("t", "1", "app"); gw.ha_notify("текст2"); check("Telegram first when set", POSTS[-1] == ("tg", "текст2"))
gw.telegram_direct("x"); check("direct", POSTS[-1] == ("tg", "x"))

reg = CheckRegistry(paths.STATE / "checks.json"); gw.register(reg)
published = []
fac = types.SimpleNamespace(config=cfg, checks=reg, bus=types.SimpleNamespace(publish=published.append))
import logging
eng = WatchdogEngine(fac, logging.getLogger("t"))
t = eng.tick(); check("engine on the generic watch: first run waits for confirmation", t["ha_reachable"] and not [k for k in t["problems"] if k.startswith("integration")])
t = eng.tick(); check("second run → problem and one alert", "integration:e2" in t["problems"] and [a.key for a in published if a.key.startswith("integration")] == ["integration:e2"])
gone = []
fac.incidents = types.SimpleNamespace(withdraw=lambda keys: gone.append(list(keys)))
own = reg.owner("integration:e2"); reg.set_enabled(own, False)
t = eng.tick(); check("a paused check: its problems leave the open incident too (AH-202), with no 'recovered' alert",
                      gone == [["integration:e2"]] and "integration:e2" not in t["problems"] and not [a for a in published if a.kind == "resolved"])
reg.set_enabled(own, True); del fac.incidents
link.forget(); check("forget removes token and address", not KR.d and not link.configured())
t = eng.tick(); check("no HA → no alarms, just 'not configured'", t["not_configured"] and t["ha_reachable"] is None and len([a for a in published if a.source == "ha"]) == 0)
print(f"{ok} ok, {fail} fail")

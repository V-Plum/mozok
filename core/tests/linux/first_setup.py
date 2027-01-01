"""Майстер на чистому сервері без вікна (AH-317): справжні ядро й служба агентів, запити йдуть мережевим портом, як від
браузера. Вигадані Home Assistant і сам claude; сторінку й справжній вхід у claude звідси не перевірити."""
import http.server
import json
import shutil
import subprocess
import threading
import time

LINK = "https://claude.example/oauth/authorize?state=ci"
CLAUDE = f"""#!/bin/sh
case "$*" in
  *"auth status"*) echo '{{"loggedIn": false}}';;
  *"auth login"*) echo "visit: {LINK}"; sleep 60;;
  *) echo "2.1.0 (Claude Code)";;
esac
"""
TOKEN = "ci-home-token"


# Термінал очима сторінки: канал WebSocket того самого порту. Виконує python із залежностями ядра.
READ = """
import json, ssl, sys
from websockets.sync.client import connect
host, sid, cookie, key, until = json.loads(sys.stdin.read())
ctx = ssl._create_unverified_context()
seen = ''
with connect(f'wss://{host}/api/v1/agents/{sid}/io', ssl=ctx, origin='https://' + host, subprotocols=['mozok', key], additional_headers={'Cookie': cookie}) as ws:
    while until not in seen:
        seen += json.loads(ws.recv(timeout=20)).get('d') or ''
print('SEEN')
"""


class Home(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        good = self.headers.get("Authorization") == "Bearer " + TOKEN
        body = json.dumps({"version": "2026.12.4", "components": ["api"], "location_name": "CI"} if self.path == "/api/config" else []).encode()
        self.send_response(200 if good else 401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def run(ask, device: dict, pin: str, agent_home, check, host: str, python: str) -> None:
    """ask(шлях, тіло, заголовки) → (код, відповідь, cookie); device — заголовки пристрою власника."""
    def setup(headers=None):
        return ask("/api/v1/setup", headers=headers or device)[1]

    def until(good, sec=40):
        end, d = time.time() + sec, setup()
        while time.time() < end and not good(d):
            time.sleep(1)
            d = setup()
        return d
    step = lambda d, i: next((s for s in d.get("steps", []) if s["id"] == i), {})
    rows = lambda d: {x["id"]: x for x in (d.get("preflight") or {}).get("items", [])}
    do = lambda action, headers, **p: ask("/api/v1/setup", {"action": action, "params": p}, headers)

    d = until(lambda d: rows(d).get("sandbox", {}).get("detail") != "Перевіряю…")
    print("note the wizard on a clean server:", json.dumps({"steps": {s["id"]: [s["state"], s.get("detail")] for s in d.get("steps", [])},
                                                            "preflight": {k: [v["state"], v.get("detail")] for k, v in rows(d).items()}}, ensure_ascii=False))
    check("the wizard looks at this computer and the agents' sandbox", rows(d).get("machine", {}).get("state") in ("ok", "warn") and rows(d).get("sandbox", {}).get("state") in ("ok", "warn") and "antivirus" not in rows(d), d)
    check("no step is broken on Linux", d.get("steps") and not any(s["state"] == "error" or "Не вдалося перевірити" in str(s.get("detail")) for s in d["steps"]), d)
    code, no, _ = do("skip", device, step="alerts")
    check("nothing changes before the PIN", code == 403 and no.get("code") == "pin" and step(setup(), "alerts").get("state") == "todo", no)
    key = ask("/api/v1/web/owner/pin", {"pin": pin}, device)[1].get("key", "")
    mine = {**device, "X-Mozok-Owner": key}
    code, d, _ = do("skip", mine, step="alerts")
    check("after it a step can be skipped", code == 200 and step(d, "alerts").get("state") == "skipped", (code, d))

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 18123), Home)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:18123"
    check("a wrong token is refused", ask("/api/v1/home", {"url": url, "token": "nope"}, mine)[0] == 400)
    code, d, _ = ask("/api/v1/home", {"url": url, "token": TOKEN}, mine)
    check("Home Assistant is connected with a token", code == 200 and d.get("configured") is True and TOKEN not in json.dumps(d), (code, d))
    check("and the wizard sees it", step(until(lambda d: step(d, "home").get("state") == "done"), "home").get("state") == "done", step(setup(), "home"))

    exe = agent_home / ".local/bin/claude"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text(CLAUDE)
    exe.chmod(0o755)
    shutil.chown(agent_home / ".local", "mozok-agent", "mozok-agent")
    shutil.chown(exe.parent, "mozok-agent", "mozok-agent")
    d = until(lambda d: step(d, "agent").get("installed"))
    check("an installed agent is noticed, signing in is by a link", step(d, "agent").get("installed") is True and step(d, "agent").get("by_link") is True, step(d, "agent"))
    code, d, _ = do("terminal", mine, what="claude_login")
    check("the sign-in terminal opens in the agents' service", code == 200 and d.get("terminal") and d.get("terminal_for") == "claude", (code, d))
    tab = d.get("terminal") or ""
    r = subprocess.run([python, "-c", READ], input=json.dumps([host, tab, device["Cookie"], device["X-Mozok-Device"], LINK]), capture_output=True, text=True, timeout=60)
    check("the page sees the sign-in link in it", "SEEN" in r.stdout, r.stderr[-800:])
    code, d, _ = do("terminal_close", mine)
    left = ask("/api/v1/agents", headers=mine)
    check("and closes", code == 200 and not d.get("terminal") and left[0] == 200 and tab and tab not in json.dumps(left[1]), (code, left))
    exe.unlink()
    got = [ask(p, headers=mine) for p in ("/api/v1/home", "/api/v1/setup")]
    check("the token is given back to nobody", [c for c, _, _ in got] == [200, 200] and TOKEN not in json.dumps([b for _, b, _ in got]))
    ask("/api/v1/home", {"forget": True}, mine)
    server.shutdown()

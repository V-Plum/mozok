"""Вхід власника: справжня команда `mozok owner` у консолі й «браузер», що приходить мережевим портом (AH-317)."""
import hashlib
import json
import re
import ssl
import subprocess
import time
import urllib.error
import urllib.request

PIN = "123456"


def sign_in(check):
    """→ (ask(шлях, тіло, заголовки) → (код, відповідь, cookie), заголовки пристрою власника, «адреса:порт»); None — не вийшло."""
    p = subprocess.Popen(["/usr/local/bin/mozok", "owner"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                         start_new_session=True, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})      # без термінала PIN читається зі stdin
    p.stdin.write(f"yes\n{PIN}\n{PIN}\n")
    p.stdin.flush()
    said, link = "", None
    for line in p.stdout:
        said += line
        link = link or re.search(r"https://([\d.]+):(\d+)/#owner=(\S+)", line)
        if "Waiting" in line:
            break
    if not link:
        p.kill()
        log = subprocess.run(["journalctl", "-u", "mozok", "-n", "60", "--no-pager"], capture_output=True, text=True).stdout
        return check("the command gives a link", False, said + log)
    host, port, secret = link[1], int(link[2]), link[3]
    seen = hashlib.sha256(ssl.PEM_cert_to_DER_cert(ssl.get_server_certificate((host, port)))).digest()
    check("the command shows the certificate this address really has", ":".join(f"{b:02X}" for b in seen) in said, said)
    ctx = ssl._create_unverified_context()
    def ask(path, body=None, headers=None):
        req = urllib.request.Request(f"https://{host}:{port}{path}", json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=20) as r:
                return r.status, json.loads(r.read()), r.headers.get("set-cookie") or ""
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}"), ""
    got = ask("/api/v1/web/owner", {"secret": secret, "name": "CI"})[1]
    waiting = ask("/api/v1/web/owner", {"ticket": got.get("ticket", "")})[1]
    p.stdin.write(got.get("check", "") + "\n")
    p.stdin.flush()
    end, answer, cookie = time.time() + 30, {}, ""
    while time.time() < end and answer.get("state") != "in":
        _, answer, cookie = ask("/api/v1/web/owner", {"ticket": got.get("ticket", "")})
        time.sleep(0.5)
    rest = p.communicate(timeout=30)[0]
    check("the browser is in only after its digits were typed in the console", waiting == {"state": "wait"} and answer.get("state") == "in" and p.returncode == 0 and "Agents run there too" in rest, (waiting, answer.get("state"), rest))
    half = {"Cookie": cookie.split(";")[0]}
    check("the owner's cookie alone opens nothing", ask("/api/v1/web/me", headers=half)[0] == 401 and ask("/api/v1/web/me", headers={**half, "X-Mozok-Device": answer.get("device_key", "")})[0] == 200)
    return ask, {**half, "X-Mozok-Device": answer.get("device_key", "")}, f"{host}:{port}"

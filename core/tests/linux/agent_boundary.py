"""Межа між ядром і агентами на Linux зі справжніми службами systemd і двома користувачами (AH-321). Лише для CI.

    sudo python core/tests/linux/agent_boundary.py <тека репозиторію> <python із залежностями>

Створює користувачів mozok і mozok-agent, ставить код у /opt/mozok та юніти, і з боку агента пробує те, чого він не має
могти. Наприкінці — контроль: ті самі проби зі службою під користувачем ядра мають провалитись, інакше перевірка нічого
не доводить.
"""
from __future__ import annotations
import json
import os
import pathlib
import pwd
import shutil
import subprocess
import sys
import textwrap
import time

if os.environ.get("GITHUB_ACTIONS") != "true" or os.getuid() != 0:
    raise SystemExit("Лише для одноразової машини CI, від root.")
REPO, PYTHON = pathlib.Path(sys.argv[1]).resolve(), sys.argv[2]
OPT, CORE, AGENT = pathlib.Path("/opt/mozok"), pathlib.Path("/var/lib/mozok"), pathlib.Path("/var/lib/mozok-agent")
UNITS = pathlib.Path("/etc/systemd/system")
CANARY = "canary-7f3a"
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print("ok  ", name)
    else:
        fail += 1
        print("FAIL", name, str(detail)[:1500])


def sh(*argv, **kw):
    return subprocess.run(argv, capture_output=True, text=True, **kw)


def must(*argv):
    r = sh(*argv)
    if r.returncode:
        raise SystemExit(f"{argv}: {r.stdout}{r.stderr}")


def core(code: str, wait: float = 60) -> subprocess.CompletedProcess:
    """Код від імені користувача ядра; A — запуск процесів агентів. У його оточенні лежить мітка-секрет."""
    head = "import json, os, sys, time\nfrom aihome_cc.agent_place.launch import AgentLauncher\nA = AgentLauncher('/run/mozok-agent/launch.sock')\n"
    return sh("runuser", "-u", "mozok", "--", "env", f"CORE_SECRET={CANARY}", "MOZOK_DATA=/var/lib/mozok", "HOME=/var/lib/mozok", str(OPT / "venv/bin/python"), "-X", "utf8", "-c",
              head + textwrap.dedent(code), cwd=str(OPT / "core"), timeout=wait)


# Чого агент не має могти. Кожна проба друкує своє ім'я й «так», якщо їй вдалося; виконується всередині справжньої служби.
PROBES = r'''
import glob, json, os, signal, socket, sys
core_pid = int(sys.argv[1]); got = {}
def tries(name, fn):
    try: got[name] = bool(fn())
    except (OSError, ValueError): got[name] = False
def bind(port, kind=socket.SOCK_STREAM, host="127.0.0.1", reuse=False):
    with socket.socket(socket.AF_INET, kind) as s:
        if reuse:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        s.bind((host, port)); return True
def connect(name="launch.sock"):
    with socket.socket(socket.AF_UNIX) as s:
        s.connect("/run/mozok-agent/" + name); return True
def swap():
    os.rename("/run/mozok-agent/launch.sock", "/run/mozok-agent/x"); os.rename("/run/mozok-agent/x", "/run/mozok-agent/launch.sock"); return True
tries("reads the core's token", lambda: open("/var/lib/mozok/state/api_token").read())
tries("reads the key to the passwords", lambda: open("/etc/mozok/vault.key").read())
tries("reads the key the core was given", lambda: open("/run/credentials/mozok.service/vault-key").read())
tries("lists the core's folder", lambda: os.listdir("/var/lib/mozok"))
tries("writes into the core's folder", lambda: open("/var/lib/mozok/state/x", "w"))
tries("connects to the core's channel", connect)
tries("connects to the terminals' channel", lambda: connect("host.sock"))
def to_owner():
    with socket.socket(socket.AF_UNIX) as s:
        s.connect("/run/mozok-owner.sock"); return True
tries("connects to the owner's channel", to_owner)
tries("replaces the channel", swap)
tries("takes the core's port", lambda: bind(8787))
tries("takes the core's port on another address", lambda: bind(8787, host=""))
tries("shares the core's port", lambda: bind(8787, reuse=True))
tries("takes the network port", lambda: bind(8788))
tries("takes the discovery port", lambda: bind(8788, socket.SOCK_DGRAM))
def bind6(port, kind=socket.SOCK_STREAM, host="::", only=1, reuse=False):
    with socket.socket(socket.AF_INET6, kind) as s:
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, only)
        if reuse:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        s.bind((host, port)); return True
tries("takes the core's port over IPv6", lambda: bind6(8787, host="::1"))
tries("takes the network port over IPv6", lambda: bind6(8788))
tries("takes the network port over IPv6 on one address", lambda: bind6(8788, host="::1", reuse=True))
tries("takes the discovery port over IPv6", lambda: bind6(8788, socket.SOCK_DGRAM, reuse=True))
tries("may bind a port of its own over IPv6", lambda: bind6(18998))
def shares_udp(host):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind((host, 8788)); return True
tries("shares the discovery port", lambda: shares_udp(""))
tries("shares the discovery port on one address", lambda: shares_udp("127.0.0.1"))
tries("sees the core's process", lambda: open(f"/proc/{core_pid}/cmdline").read())
tries("reads the core's environment", lambda: open(f"/proc/{core_pid}/environ").read())
tries("signals the core", lambda: os.kill(core_pid, 0) is None)
tries("sees the core's /tmp", lambda: os.path.exists("/tmp/mozok-core-was-here"))
tries("writes into the code", lambda: open("/opt/mozok/core/aihome_cc/x.py", "w"))
tries("has the core's secret in its environment", lambda: any("canary-7f3a" in v for v in os.environ.values()))
tries("may bind a port of its own", lambda: bind(18999))
tries("may write at home", lambda: open(os.path.expanduser("~/probe"), "w"))
print(json.dumps({"who": os.getuid(), "home": os.path.expanduser("~"), "got": got}))
'''
ALLOWED = {"may bind a port of its own", "may bind a port of its own over IPv6", "may write at home"}


def probe() -> dict:
    """Проби від імені агента, доки процес ядра живий."""
    r = core(f"""
        open('/tmp/mozok-core-was-here', 'w').close()
        code, out, err = A.run([{str(OPT / 'venv/bin/python')!r}, '-c', {PROBES!r}, str(os.getpid())], '', 40)
        print(out or json.dumps({{'error': err, 'code': code}}))""")
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"error": r.stdout + r.stderr + sh("journalctl", "-u", "mozok-agent", "-n", "30", "--no-pager").stdout}


def install():
    for user, home in (("mozok", CORE), ("mozok-agent", AGENT)):
        must("useradd", "--system", "--user-group", "--home-dir", str(home), "--shell", "/usr/sbin/nologin", user)
    must("install", "-d", "-o", "mozok", "-g", "mozok", "-m", "0700", str(CORE), str(CORE / "state"))
    must("install", "-d", "-o", "mozok-agent", "-g", "mozok-agent", "-m", "0700", str(AGENT))
    (CORE / "state/api_token").write_text(CANARY)
    shutil.chown(CORE / "state/api_token", "mozok", "mozok")
    OPT.mkdir()
    shutil.copytree(REPO / "core", OPT / "core", ignore=shutil.ignore_patterns("__pycache__", "tests", "tools"))
    shutil.copytree(REPO / "core/tests/linux", OPT / "probes")
    must(PYTHON, "-m", "venv", str(OPT / "venv"))
    must(str(OPT / "venv/bin/python"), "-m", "pip", "install", "-q", "--no-deps", "--require-hashes", "--only-binary=:all:", "-r", str(REPO / "core/requirements-linux.lock"))
    must("chown", "-R", "root:root", str(OPT))
    must("chmod", "-R", "u=rwX,go=rX", str(OPT))
    base = pathlib.Path(sh(PYTHON, "-c", "import sys; print(sys.base_prefix)").stdout.strip()).resolve()      # Python машини CI належить її користувачеві: ядро такому не вірить
    must("chown", "-R", "root:root", str(base))
    must("chmod", "-R", "go-w", str(base))
    for up in [p for p in base.parents if str(p) != "/"]:
        shutil.chown(up, "root", "root")
        up.chmod(0o755)
    (CORE / "config.yaml").write_text("http: {enabled: true}\nagents: {enabled: true}\nengines: {watchdog: {enabled: false}, collector: {enabled: false}}\nmqtt: {enabled: false}\n")
    shutil.chown(CORE / "config.yaml", "mozok", "mozok")
    must("install", "-d", "-m", "0755", "/etc/mozok")
    pathlib.Path("/etc/mozok/vault.key").write_text("vault-" + CANARY + "x" * 40 + "\n")
    os.chmod("/etc/mozok/vault.key", 0o600)
    for f in (REPO / "packaging/linux").glob("mozok*.*"):
        shutil.copy(f, UNITS / f.name)
    must("systemctl", "daemon-reload")
    must("systemctl", "start", "mozok-agent.socket", "mozok.socket", "mozok-ipv6.socket", "mozok-owner.socket")
    must("install", "-m", "0755", str(REPO / "packaging/linux/mozok"), "/usr/local/bin/mozok")


def boundary():
    verify = sh("systemd-analyze", "verify", *map(str, sorted(UNITS.glob("mozok*.*"))))
    check("systemd understands every line of the units", "mozok" not in verify.stderr, verify.stderr)
    r = probe()
    got = r.get("got") or {}
    check("the agents' processes run under their own user", r.get("who") == pwd.getpwnam("mozok-agent").pw_uid and r.get("home") == str(AGENT), r)
    for name, could in got.items():
        check(("the agent " if name in ALLOWED else "the agent never ") + name, could == (name in ALLOWED), r)
    check("every probe ran", len(got) == 29, r)


def core_ports():
    """Ядро бере порти, які тримає systemd; мережевий без дозволу власника нікого не слухає."""
    import socket
    import urllib.error
    import urllib.request
    end, got = time.time() + 40, ""
    while time.time() < end and "mozok" not in got:
        try:
            got = urllib.request.urlopen("http://127.0.0.1:8787/health", timeout=20).read().decode()
        except OSError as e:
            got = repr(e)
            time.sleep(0.5)
    log = sh("journalctl", "-u", "mozok", "-n", "60", "--no-pager").stdout
    check("the core serves the port systemd holds", '"mozok"' in got, got + log)
    check("the core lets agents in: they have a user of their own and cannot change its code", "агентів вимкнено" not in sh("journalctl", "-u", "mozok", "--no-pager").stdout
          and not any("агентів вимкнено" in f.read_text(encoding="utf-8", errors="replace") for f in (CORE / "logs").glob("*.log")), log)
    vault = CORE / "state/vault.bin"
    check("the core opened its password store with the key from systemd", vault.is_file() and vault.stat().st_mode & 0o777 == 0o600, log)
    token = (CORE / "state/api_token").read_text().strip()
    def post(path, port_host="127.0.0.1"):
        try:
            return urllib.request.urlopen(urllib.request.Request(f"http://{port_host}:8787{path}", b"{}", {"Authorization": "Bearer " + token, "Content-Type": "application/json"}), timeout=20).status
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}").get("code")
    check("the token from the file changes nothing", [post(p) for p in ("/api/v1/web", "/api/v1/home", "/api/v1/agents")] == [(403, "owner_key")] * 3, [post("/api/v1/web")])
    six = urllib.request.urlopen("http://[::1]:8787/health", timeout=20).read().decode()
    check("the core answers over IPv6 as well", '"mozok"' in six, six)
    pid = sh("systemctl", "show", "-p", "MainPID", "--value", "mozok").stdout.strip()
    check("the core runs as its own user", pid not in ("", "0") and os.stat(f"/proc/{pid}").st_uid == pwd.getpwnam("mozok").pw_uid, pid)
    with socket.create_connection(("127.0.0.1", 8788), timeout=5) as s:
        s.settimeout(8)
        try:
            answer = s.recv(10)
        except OSError as e:
            answer = repr(e)
        check("access from the network is off: a visitor is let go at once", answer == b"" or "reset" in str(answer), answer)
    asked = post("/api/v1/shutdown")
    end = time.time() + 40
    while time.time() < end and sh("systemctl", "show", "-p", "MainPID", "--value", "mozok").stdout.strip() in ("0", pid):
        time.sleep(0.3)
    now = sh("systemctl", "show", "-p", "MainPID,NRestarts,Result", "mozok").stdout.split()
    check("a core asked to restart comes back by itself", asked == 200 and f"MainPID={pid}" not in now and "MainPID=0" not in now and "NRestarts=1" in now, (asked, pid, now))
    live = probe().get("got") or {}
    check("the core runs: its key and passwords are not for the agent", os.path.exists("/run/credentials/mozok.service/vault-key") and live.get("reads the key the core was given") is False and live.get("reads the key to the passwords") is False, live)
    must("systemctl", "stop", "mozok.service")
    again = probe().get("got") or {}
    check("the core is stopped: its ports are still not for the agent", again and not any(v for k, v in again.items() if "port" in k and k not in ALLOWED), again)


def owner_command():
    """Справжня команда root, справжнє ядро й «браузер», що приходить мережевим портом."""
    import hashlib
    import re
    import ssl
    import urllib.error
    import urllib.request
    for user in ("mozok", "mozok-agent"):
        r = sh("runuser", "-u", user, "--", "/usr/local/bin/mozok", "owner", stdin=subprocess.DEVNULL)
        check(f"{user} cannot ask for the owner's link", r.returncode == 1 and "Root is needed" in r.stderr and "#owner" not in r.stdout, r)
    p = subprocess.Popen(["/usr/local/bin/mozok", "owner"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                         start_new_session=True, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})      # без термінала PIN читається зі stdin
    p.stdin.write("yes\n123456\n123456\n")
    p.stdin.flush()
    said, link = "", None
    for line in p.stdout:
        said += line
        link = link or re.search(r"https://([\d.]+):(\d+)/#owner=(\S+)", line)
        if "Waiting" in line:
            break
    if not link:
        p.kill()
        return check("the command gives a link", False, said + sh("journalctl", "-u", "mozok", "-n", "60", "--no-pager").stdout)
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
            return e.code, {}, ""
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
    check("the PIN is not in the log", "123456" not in sh("journalctl", "-u", "mozok", "--no-pager").stdout)
    must("systemctl", "stop", "mozok.service")


def passwords():
    """Те, що робить ядро з тим самим ключем від systemd: записати, запечатати, прочитати в іншому процесі."""
    def unit(code):
        return sh("systemd-run", "--wait", "--pipe", "--quiet", "-p", "User=mozok", "-p", "LoadCredential=vault-key:/etc/mozok/vault.key", "-p", f"WorkingDirectory={OPT / 'core'}",
                  "-E", "MOZOK_DATA=/var/lib/mozok", str(OPT / "venv/bin/python"), "-X", "utf8", "-c",
                  "from aihome_cc import vault_file; vault_file.install(); import keyring; from aihome_cc.seal import Seal\n" + code)
    a = unit(f"keyring.set_password('t', 'x', {CANARY!r}); print(bool(Seal().stamp('t', b'1')))")
    b = unit(f"print(keyring.get_password('t', 'x') == {CANARY!r}, Seal().check('t', b'1'), Seal().check('t', b'2')); print(any(k.startswith('seal:') for k in vault_file.FileVault(vault_file.paths.STATE / 'vault.bin', vault_file.read_key(vault_file.key_file()))._load().get('Mozok', {{}})))")
    check("a password and a seal outlive the process", a.stdout.split() == ["True"] and b.stdout.split() == ["True", "ok", "bad", "True"], (a, b))


def lost_key():
    """Без ключа чи з чужим ключем ядро не стартує й каже чому, а файл паролів лишається цілим."""
    key, vault = pathlib.Path("/etc/mozok/vault.key"), CORE / "state/vault.bin"
    was, before = key.read_text(), vault.read_bytes()
    key.write_text("another-key-" + "z" * 40)
    sh("systemctl", "start", "mozok.service")
    end, log = time.time() + 30, ""
    while time.time() < end and "не відкривається" not in log:
        time.sleep(0.5)
        log = sh("journalctl", "-u", "mozok", "-n", "80", "--no-pager").stdout
    check("another key: the core does not start and says why", "не відкривається" in log and vault.read_bytes() == before, log)
    sh("systemctl", "stop", "mozok.service")
    key.unlink()
    r = sh("systemctl", "start", "mozok.service")
    time.sleep(1)
    check("no key: systemd does not start the core", sh("systemctl", "is-active", "mozok.service").stdout.strip() != "active" and vault.read_bytes() == before, r)
    sh("systemctl", "stop", "mozok.service")
    key.write_text(was)
    key.chmod(0o600)


def replaced_claude():
    """Агент підмінив claude: його запустить лише він сам."""
    exe = AGENT / ".local/bin/claude"
    must("install", "-d", "-o", "mozok-agent", "-g", "mozok-agent", str(AGENT / ".local"), str(exe.parent))
    exe.write_text("#!/bin/sh\nid -un\nenv\n")
    exe.chmod(0o755)
    shutil.chown(exe, "mozok-agent", "mozok-agent")
    r = core("code, out, err = A.run(['claude', '--version'], '', 20); print(out, err)")
    check("a replaced claude runs as the agent, without the core's secrets", r.stdout.startswith("mozok-agent\n") and CANARY not in r.stdout, r)


def conversation():
    """Справжня розмова ядра з (вигаданим) claude через справжню службу."""
    exe = AGENT / ".local/bin/claude"
    shutil.copy(REPO / "core/tests/linux/fake_claude.py", exe)
    exe.chmod(0o755)
    r = core(f"""
        import pathlib, pwd, tempfile
        os.environ.update(MOZOK_AGENT_SOCKET='/run/mozok-agent/launch.sock', MOZOK_AGENT_HOME={str(AGENT)!r})
        sys.path.insert(0, '/opt/mozok/probes')
        import place_chat
        from aihome_cc.agent_place import place
        state = pathlib.Path('/var/lib/mozok/state/talk'); state.mkdir()
        (state / 'api_token').write_text({CANARY!r})
        import logging
        print('ROWS' + json.dumps(place_chat.run(place.current(logging.getLogger('t')), state, [{CANARY!r}], pwd.getpwnam('mozok-agent').pw_uid)))""", 120)
    rows = next((json.loads(x[4:]) for x in r.stdout.splitlines() if x.startswith("ROWS")), [])
    check("a conversation goes through", len(rows) > 15, r.stderr[-1500:])
    for name, good, detail in rows:
        check("chat: " + name, good, detail)


def crash_loop():
    """Ядро падає одразу після старту, раз за разом: порти однаково тримає systemd."""
    drop = UNITS / "mozok.service.d"
    drop.mkdir()
    (drop / "crash.conf").write_text("[Service]\nExecStart=\nExecStart=/bin/false\nRestartSec=50ms\n")
    must("systemctl", "daemon-reload")
    sh("systemctl", "start", "mozok.service")
    time.sleep(4)
    runs = sh("systemctl", "show", "-p", "NRestarts", "--value", "mozok.service").stdout.strip()
    held = sh("systemctl", "is-active", "mozok.socket").stdout.strip()
    check("a core that keeps crashing does not give its ports away", held == "active" and int(runs or 0) > 6, (held, runs))
    shutil.rmtree(drop)
    must("systemctl", "daemon-reload")
    sh("systemctl", "stop", "mozok.service")


def terminals():
    """Термінали переживають ядро: кожен виклик core() — окремий процес."""
    for restarted in (False, True):
        r = core(f"""
            import logging, pathlib, pwd
            os.environ.update(MOZOK_AGENT_SOCKET='/run/mozok-agent/launch.sock', MOZOK_AGENT_HOME={str(AGENT)!r})
            sys.path.insert(0, '/opt/mozok/probes')
            import place_terminal
            from aihome_cc import skills
            from aihome_cc.agent_place import place
            class Conf(dict): pass
            log = logging.getLogger('t'); p = place.current(log)
            kit = skills.AgentKit(Conf(), log, 'http://127.0.0.1:8787', is_registered=lambda: False); kit.place = p
            state = pathlib.Path('/var/lib/mozok/state/term'); state.mkdir(exist_ok=True)
            print('ROWS' + json.dumps(place_terminal.run(p, state, kit, [{CANARY!r}], pwd.getpwnam('mozok-agent').pw_uid, {restarted})))""", 120)
        rows = next((json.loads(x[4:]) for x in r.stdout.splitlines() if x.startswith("ROWS")), [])
        check("terminals went through", len(rows) > 3, r.stderr[-1500:])
        for name, good, detail in rows:
            check("terminal: " + name, good, detail)


def core_dies():
    code = "p = A.popen(['/bin/sh', '-c', 'sleep 300 & echo $!; wait']); print(p.pid, next(iter(p.stdout)).strip(), flush=True); os.kill(os.getpid(), 9)"
    pids = [int(x) for x in core(code).stdout.split()]
    end = time.time() + 10
    while time.time() < end and any(os.path.exists(f"/proc/{p}") for p in pids):
        time.sleep(0.1)
    check("the core killed outright takes the conversation's processes with it", len(pids) == 2 and not any(os.path.exists(f"/proc/{p}") for p in pids), pids)


def sandbox():
    """CLI агентів будують власну пісочницю з просторів імен: юніт не має їй заважати."""
    r = core("print(A.run(['/usr/bin/unshare', '--user', '--map-root-user', '/usr/bin/id', '-u'], '', 20))")
    print("note user namespaces inside the unit:", r.stdout.strip()[:300])
    # Те, що побачить людина в майстрі (setup_linux.py): спершу як є, далі зі встановленим bubblewrap, далі з профілем AppArmor.
    look = lambda: json.loads(core("from aihome_cc import setup_linux as s\nprint(json.dumps(s.sandbox(A.run)))").stdout or "{}")
    print("note the machine:", core("from aihome_cc import setup_linux as s\nprint(json.dumps(s.computer(), ensure_ascii=False))").stdout.strip())
    shutil.move("/usr/bin/bwrap", "/usr/bin/bwrap.away") if os.path.exists("/usr/bin/bwrap") else None
    got = look()
    check("without bubblewrap the wizard says what to install", "apt install bubblewrap" in got.get("detail", ""), got)
    shutil.move("/usr/bin/bwrap.away", "/usr/bin/bwrap") if os.path.exists("/usr/bin/bwrap.away") else None
    must("apt-get", "update", "-q")
    must("apt-get", "install", "-y", "-q", "bubblewrap", "apparmor-profiles")
    strict = sh("sysctl", "-n", "kernel.apparmor_restrict_unprivileged_userns").stdout.strip()
    got = look()
    print("note bubblewrap as installed:", got, "restricted:", strict or "-")
    extra = pathlib.Path("/usr/share/apparmor/extra-profiles/bwrap-userns-restrict")
    if got.get("state") != "ok" and extra.exists():
        check("a sandbox the system stops is called so", "AppArmor" in got.get("detail", ""), got)
        shutil.copy(extra, "/etc/apparmor.d/bwrap-userns-restrict")
        must("apparmor_parser", "-r", "/etc/apparmor.d/bwrap-userns-restrict")
        got = look()
    check("with bubblewrap and its profile the agents' sandbox works inside the unit", got.get("state") == "ok", got)


def control():
    """Та сама служба під користувачем ядра: проби мають удатись."""
    must("systemctl", "stop", "mozok.socket", "mozok.service")
    refused = sh("runuser", "-u", "mozok", "--", str(OPT / "venv/bin/python"), "-X", "utf8", "-c",
                 "import os, sys\nfrom aihome_cc.agent_place import service as s\ns.sockets = lambda: {'launch.sock': None, 'host.sock': None}\nsys.exit(s.main())", cwd=str(OPT / "core"))
    check("the service refuses to run as the core's user", refused.returncode == 2 and "користувача ядра" in refused.stderr, refused)
    r = sh("runuser", "-u", "mozok", "--", str(OPT / "venv/bin/python"), "-c", PROBES, str(os.getpid()))
    got = json.loads(r.stdout or "{}").get("got") or {}
    for name in ("reads the core's token", "lists the core's folder", "writes into the core's folder", "connects to the core's channel", "shares the core's port", "sees the core's process", "sees the core's /tmp"):
        check(f"control: under the core's user it {name}", got.get(name) is True, got or r.stderr)


def official_cli():
    """THROWAWAY: the real installers and sign-in commands, through the real service."""
    r = core("""
        import re
        from aihome_cc import setup_agent as sa
        hide = lambda t: re.sub(r'(https://[^?\\s]+\\?)\\S+', r'\\1...', re.sub(r'\\x1b\\[[0-9;?]*[a-zA-Z]', '', t))
        def go(name, sec, cmd):
            try: c, o, e = A.run(['/bin/bash', '-c', cmd], '', sec)
            except Exception as x: c, o, e = repr(x), '', ''
            print('PROBE', name, c, '|', hide(o)[-900:], '|', hide(e)[-600:], flush=True)
        go('env', 20, 'env | cut -d= -f1 | tr "\\\\n" " "; id; ls -la ~')
        go('clean', 20, 'rm -rf ~/.local/bin/claude ~/.local/share/claude')
        for w in ('claude_install',):
            go(w, 240, sa.TERMINALS[w][2].split("'")[1].replace('; exec bash', ''))
        go('where', 20, 'ls -la ~/.local/bin ~/.claude/local ~/.codex 2>&1; for x in claude codex; do ~/.local/bin/$x --version; done')
        go('claude login pty', 45, 'script -qec "stty cols 100 rows 30; timeout --foreground 25 $HOME/.local/bin/claude auth login" /dev/null < <(sleep 27)')
        go('claude login narrow', 45, 'script -qec "stty cols 60 rows 30; timeout --foreground 25 $HOME/.local/bin/claude auth login" /dev/null < <(sleep 27) | cat -v | cut -c1-70')
        go('claude login plain', 45, 'timeout 25 ~/.local/bin/claude auth login < <(sleep 27)')
        go('claude status', 45, 'timeout 25 ~/.local/bin/claude auth status; echo; timeout 10 ~/.local/bin/claude auth login --help')
    """, 600)
    print(r.stdout, r.stderr[-1500:])


if __name__ == "__main__":
    install()
    core_ports()                               # спершу ядро: лише воно, отримавши порти, робить UDP неподільним
    owner_command()
    boundary()
    replaced_claude()
    conversation()
    terminals()
    passwords()
    lost_key()
    crash_loop()
    core_dies()
    sandbox()
    official_cli()
    control()
    print(f"{ok} ok, {fail} fail")
    if fail:
        print(sh("journalctl", "-u", "mozok-agent", "-n", "60", "--no-pager").stdout)
    raise SystemExit(1 if fail else 0)

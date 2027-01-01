"""Вікно Mozok на чистій Ubuntu (AH-322): поставити .deb, встановити з вікна службу, стати власником і лишитись на зв'язку.
Лише для CI, від root:  sudo python3 window_app.py <mozok-desktop.deb> <тека для знімків>

Вікно справжнє, під Xvfb; натискає клавіші xdotool від імені звичайного користувача. Пароль адміністратора питати нікому,
тож для двох дій Mozok його скасовує правило polkit. Що вийшло, видно зовні: служба, її власник і з'єднання вікна.
"""
import json
import os
import pathlib
import pwd
import shutil
import signal
import socket
import subprocess
import sys
import time

import window_update

if os.environ.get("GITHUB_ACTIONS") != "true" or os.getuid() != 0:
    raise SystemExit("Лише для одноразової машини CI, від root.")
WHO, OTHER, PIN = "person", "other", "123456"
RULES = {
    "/etc/polkit-1/rules.d/49-mozok-ci.rules": 'polkit.addRule(function(a, s) { if (a.id.indexOf("app.mozok.") == 0 && s.user == "%s") return polkit.Result.YES; });\n' % WHO,
    "/etc/polkit-1/localauthority/50-local.d/49-mozok-ci.pkla": "[Mozok]\nIdentity=unix-user:%s\nAction=app.mozok.*\nResultAny=yes\nResultInactive=yes\nResultActive=yes\n" % WHO,
}
ok = fail = 0
shots = pathlib.Path(sys.argv[2])
running = []


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print("ok  ", name, flush=True)
    else:
        fail += 1
        print("FAIL", name, str(detail)[:3000], flush=True)
        shot("fail-%d" % fail)
    return bool(cond)


def sh(*argv, **kw):
    return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, stdin=subprocess.DEVNULL, **kw)


def until(fn, sec):
    end = time.time() + sec
    while time.time() < end:
        got = fn()
        if got:
            return got
        time.sleep(0.5)
    return None


def env():
    home = pwd.getpwnam(WHO)
    return {"HOME": home.pw_dir, "USER": WHO, "LOGNAME": WHO, "LANG": "C.UTF-8", "PATH": "/usr/local/bin:/usr/bin:/bin", "DISPLAY": ":77",
            "XDG_RUNTIME_DIR": "/run/user/%d" % home.pw_uid, "DBUS_SESSION_BUS_ADDRESS": "unix:path=/tmp/mozok-ci-bus"}


def start(*argv):
    u = pwd.getpwnam(WHO)

    def become():
        os.setsid()
        os.initgroups(WHO, u.pw_gid)
        os.setgid(u.pw_gid)
        os.setuid(u.pw_uid)
    log = open(str(shots / (os.path.basename(argv[0]) + ".log")), "ab")
    p = subprocess.Popen(argv, env=env(), cwd=u.pw_dir, preexec_fn=become, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
    running.append(p)
    return p


def person(*argv):
    return sh("runuser", "-u", WHO, "--", "env", *["%s=%s" % x for x in env().items()], *argv)


def keys(*names):
    for k in names:
        person("xdotool", "key", "--clearmodifiers", k)
        time.sleep(0.4)


def shot(name):
    person("import", "-window", "root", "/tmp/mozok-shot.png")
    if os.path.exists("/tmp/mozok-shot.png"):
        shutil.move("/tmp/mozok-shot.png", str(shots / (name + ".png")))


def service():
    try:
        with socket.create_connection(("127.0.0.1", 8787), timeout=2) as s:
            s.sendall(b"GET /health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
            return b"200" in s.recv(100)
    except OSError:
        return False


def owners():
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(20)
        s.connect("/run/mozok-owner.sock")
        s.sendall(b'{"do": "status"}\n')
        return json.loads(s.makefile().readline())


def channels():
    """Порти, з яких вікно зараз з'єднане зі службою."""
    got = sh("ss", "-Htnp", "state", "established", "dst", "127.0.0.1:8788").stdout
    return {line.split()[2].rsplit(":", 1)[1] for line in got.splitlines() if "WebKit" in line}


def live(sec=60):
    """Канал подій: з'єднання, яке тримається довше, ніж сервер терпить мовчазне (5 с). Повторні запити стільки не живуть на одному порту."""
    def held():
        was = channels()
        time.sleep(12)
        return was & channels()
    return until(held, sec)


def window():
    return until(lambda: person("xdotool", "search", "--onlyvisible", "--name", "^Mozok$").stdout.split(), 60)


def prepare(deb):
    r = sh("apt-get", "install", "-y", "-q", str(pathlib.Path(deb).resolve()), "xvfb", "xdotool", "openbox", "imagemagick", "dbus", "polkitd" if "24" in sh("lsb_release", "-rs").stdout else "policykit-1", env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"})
    if not check("the package installs with what it depends on", r.returncode == 0 and os.access("/usr/bin/mozok-desktop", os.X_OK), r.stdout[-3000:]):
        raise SystemExit(1)
    parts = [os.stat("/usr/lib/mozok-desktop/" + n) for n in ("owner", "install")]
    check("the helpers of root are root's and can be run", all(s.st_uid == 0 and s.st_mode & 0o7777 == 0o755 for s in parts), [oct(s.st_mode) for s in parts])
    check("the service is not there yet", not service() and not os.path.exists("/opt/mozok"))
    os.chmod("/opt", 0o755)          # на машинах GitHub туди може писати кожен, і установник такого не приймає
    sh("useradd", "--create-home", WHO)
    sh("useradd", "--create-home", OTHER)
    r = person("pkexec", "/usr/lib/mozok-desktop/install")
    check("without an administrator's password nothing is installed", r.returncode in (126, 127) and not os.path.exists("/opt/mozok"), (r.returncode, r.stdout))
    for path, text in RULES.items():
        if os.path.isdir(os.path.dirname(path)) or "rules.d" in path:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            pathlib.Path(path).write_text(text)
            os.chmod(path, 0o644)
    sh("systemctl", "restart", "polkit")
    run = env()["XDG_RUNTIME_DIR"]
    os.makedirs(run, mode=0o700, exist_ok=True)
    shutil.chown(run, WHO, WHO)
    start("Xvfb", ":77", "-screen", "0", "1280x900x24", "-nolisten", "tcp")
    start("dbus-daemon", "--session", "--nofork", "--address=" + env()["DBUS_SESSION_BUS_ADDRESS"])
    time.sleep(2)
    start("openbox")
    time.sleep(1)


def main():
    prepare(sys.argv[1])
    app = start("mozok-desktop")
    if not check("the window opens", window(), app.poll()):
        return
    time.sleep(3)
    shot("1-choice")
    keys("Tab", "Return")                                        # «На цьому комп'ютері»
    check("the service is installed from the window", until(service, 240))
    until(lambda: os.path.exists("/etc/mozok/vault.key"), 10)
    time.sleep(3)
    shot("2-key")
    check("the owner is not asked for before the key is saved", not owners()["owners"])
    keys("Tab", "Tab", "Return")                                 # «Ключ збережено»
    time.sleep(1)
    shot("3-pin")
    person("xdotool", "type", PIN)
    keys("Tab")
    person("xdotool", "type", PIN)
    keys("Return")
    got = until(lambda: owners()["owners"], 60)
    time.sleep(4)
    shot("4-in")
    check("the window is the owner's device, and nothing was typed in a console", got and len(got) == 1 and got[0]["ip"] == "127.0.0.1" and socket.gethostname() in got[0]["name"], got)
    r = sh("runuser", "-u", OTHER, "--", "pkexec", "/usr/lib/mozok-desktop/owner")
    check("another person here gets no link", r.returncode in (126, 127) and "secret" not in r.stdout, (r.returncode, r.stdout))
    check("access from the network stayed off", owners()["access"] is False)
    check("the page keeps its live channel over the service's own certificate", live())
    saved = json.loads((pathlib.Path(env()["HOME"]) / ".local/share/mozok-desktop/shell.json").read_text())
    check("the page of the service may call the shell", "theme" in saved.get("look", ""), saved.get("look"))

    # комп'ютер отримав нову адресу: служба міняє сертифікат, а вікно відкрите
    leaf = sh("sh", "-c", "openssl s_client -connect 127.0.0.1:8788 </dev/null 2>/dev/null | openssl x509 -fingerprint -noout").stdout
    sh("ip", "addr", "add", "192.168.77.1/32", "dev", "lo")
    sh("ip", "route", "add", "192.168.255.255/32", "dev", "lo", "src", "192.168.77.1")
    new = until(lambda: sh("sh", "-c", "openssl s_client -connect 127.0.0.1:8788 </dev/null 2>/dev/null | openssl x509 -fingerprint -noout").stdout not in (leaf, ""), 60)
    check("a new address: the service has a new certificate", new and leaf)
    sh("systemctl", "restart", "mozok.service")
    until(service, 60)
    check("the open window finds its way back by itself", live(150))
    shot("5-new-certificate")

    os.killpg(app.pid, signal.SIGTERM)
    app.wait(20)
    check("the window is closed, the service works on", until(lambda: not channels(), 20) and service() and sh("systemctl", "is-active", "mozok").stdout.strip() == "active")
    app = start("mozok-desktop")
    check("opened again, it is in without any question", window() and live())
    again = start("mozok-desktop")
    check("a second start gives way to the window that is open", until(lambda: again.poll() is not None, 20) and app.poll() is None)
    check("still one device", len(owners()["owners"]) == 1)
    shot("6-again")

    check("the model of the wake word came with the package", "слова-активатора" not in (shots / "mozok-desktop.log").read_text(errors="replace"))
    home = pathlib.Path(env()["HOME"]) / ".local/share"
    private = {str(d): oct(d.stat().st_mode & 0o777) for d in (home / "mozok-desktop", home / "app.mozok.desktop")}
    check("what opens the service is the person's alone", set(private.values()) == {"0o700"}, private)

    window_update.update(check, sys.argv[1])
    check("the open window goes on with the new service", live(150) and app.poll() is None)
    before = os.stat("/proc/%d/exe" % app.pid).st_ino
    person("xdotool", "windowminimize", window()[0])             # згорнуте нікому не заважає: у цю мить воно переходить на нову програму
    check("once it is out of sight, the window starts its new version in the same place", until(lambda: app.poll() is None and os.stat("/proc/%d/exe" % app.pid).st_ino != before, 90) and live(90))
    start("mozok-desktop").wait(20)                              # другий запуск показує те саме вікно
    check("the new one comes back into sight", window() and app.poll() is None)
    time.sleep(3)
    shot("7-new-version")
    person("xdotool", "key", "--clearmodifiers", "alt+F4")
    check("there is no tray here: closing the window quits it, and the service works on", until(lambda: app.poll() is not None, 20) and service())


try:
    shots.mkdir(parents=True, exist_ok=True)
    os.chmod(str(shots), 0o777)
    main()
finally:
    for p in reversed(running):
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGTERM)
    (shots / "journal.log").write_text(sh("journalctl", "-u", "mozok", "-u", "polkit", "-n", "200", "--no-pager").stdout)
    if fail:
        for f in sorted(shots.glob("*.log")):
            print("==", f.name)
            print(f.read_text(errors="replace")[-3000:])
print("RESULT %d ok, %d failed" % (ok, fail))
raise SystemExit(1 if fail or not ok else 0)

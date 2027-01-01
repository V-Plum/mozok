"""Оновлення Mozok на Linux і повернення попередньої версії (AH-318). Лише для CI, від root, після package.py.

    sudo python3 package_update.py <mozok-linux-x86_64.tar.gz>
    … --until-reboot <архів>, вимкнути й увімкнути комп'ютер, … --after-reboot

Нові «випуски» — той самий архів з іншою версією й потрібною поломкою, підписані разовим ключем; віддає їх сервер тут-таки.
"""
import functools
import http.server
import json
import os
import pathlib
import pwd
import shutil
import signal
import socket
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request

import owner_entry
import package
from package import CORE, OPT, active, check, log, sh

NAME = "mozok-linux-x86_64.tar.gz"
PORT = 18321
LAST, UNFINISHED = pathlib.Path("/var/lib/mozok-update/last.json"), pathlib.Path("/var/lib/mozok-update/unfinished.json")
UNITS = pathlib.Path("/usr/local/lib/systemd/system")
BROKEN = "raise SystemExit('broken on purpose')\n"
SHORT = """import json, os, socket, threading, time
from aihome_cc import __version__, systemd_sockets
def one(s):
    while True:
        c = s.accept()[0]
        c.recv(4096)
        body = json.dumps({"version": __version__}).encode()
        c.sendall(b"HTTP/1.1 200 OK\\r\\nContent-Length: %d\\r\\nConnection: close\\r\\n\\r\\n" % len(body) + body)
        c.close()
for s in systemd_sockets.received():
    if s.family == socket.AF_INET and s.type == socket.SOCK_STREAM and s.getsockname()[1] == 8787:
        s.setblocking(True)
        threading.Thread(target=one, args=(s,), daemon=True).start()
time.sleep(6)
os._exit(1)
"""
SILENT = "import time\ntime.sleep(600)\n"


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class Releases:
    """Тека, як на GitHub: latest/download/… і download/v<версія>/…"""

    def __init__(self, top, tmp):
        self.top, self.web, self.key, self.py = top, tmp / "web", tmp / "key", str(OPT / "current/python/bin/python3")
        self.web.mkdir()
        server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), functools.partial(Quiet, directory=str(self.web)))
        threading.Thread(target=server.serve_forever, daemon=True).start()

    def sign(self, file, version, name=NAME):
        r = sh(self.py, str(pathlib.Path(__file__).parent / "sign.py"), str(self.key), str(file), version, name)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    def publish(self, version, change=lambda folder: None, signed=None, name=NAME):
        """signed — версія в підписі, якщо не та, що всередині."""
        folder = self.top.with_name("mozok-" + version)
        shutil.copytree(self.top, folder, symlinks=True)
        init = folder / "core/aihome_cc/__init__.py"
        old = json.loads((folder / "release.json").read_text())
        init.write_text(init.read_text(encoding="utf-8").replace('"%s"' % old["version"], '"%s"' % version), encoding="utf-8")
        for pyc in (folder / "core/aihome_cc/__pycache__").glob("__*__.*.pyc"):      # інакше Python узяв би скомпільоване, не дивлячись на зміни
            pyc.unlink()
        change(folder)
        made = json.loads((folder / "release.json").read_text())
        (folder / "release.json").write_text(json.dumps({**made, "version": version}))
        shutil.rmtree(self.web, ignore_errors=True)
        self.web.mkdir()
        for d in ("latest/download", "download/v" + (signed or version)):
            (self.web / d).mkdir(parents=True)
        file = self.web / "download" / ("v" + (signed or version)) / NAME
        with tarfile.open(file, "w:gz", compresslevel=1) as z:
            z.add(folder, folder.name)
        shutil.rmtree(folder)
        self.sign(file, signed or version, name)
        shutil.move(str(file) + ".sig", str(self.web / "latest/download" / (NAME + ".sig")))
        return file


def version():
    try:
        with urllib.request.urlopen("http://127.0.0.1:8787/health", timeout=5) as r:
            return json.loads(r.read())["version"]
    except (OSError, ValueError, KeyError):
        return None


def update():
    r = sh("/usr/local/bin/mozok", "update", "--yes", timeout=900)
    return r, json.loads(LAST.read_text()) if LAST.exists() else {}


def until(good, sec=60):
    end = time.time() + sec
    while time.time() < end:
        if good():
            return True
        time.sleep(0.2)
    return False


def core_is(text):
    def change(folder):
        (folder / "core/aihome_cc/__main__.py").write_text(text)
    return change


def other_units(folder):
    """Інший сокет і зайвий юніт: після повернення не має лишитись ні того, ні того."""
    s = folder / "units/mozok.socket"
    s.write_text(s.read_text() + "\n# changed\n")
    (folder / "units/mozok-extra.socket").write_text("[Socket]\nListenStream=/run/mozok-extra.sock\nService=mozok.service\n[Install]\nWantedBy=sockets.target\n")
    core = folder / "units/mozok.service"
    core.write_text(core.read_text().replace("mozok-owner.socket mozok-agent.socket", "mozok-owner.socket mozok-extra.socket mozok-agent.socket"))
    r = json.loads((folder / "release.json").read_text())
    (folder / "release.json").write_text(json.dumps({**r, "units": r["units"] + ["mozok-extra.socket"]}))


def another_socket(folder):
    other_units(folder)
    s = folder / "units/mozok.socket"
    s.write_text(s.read_text() + "# once more\n")


def same(name, first, want_last):
    """Працює стара версія, і від нової нічого не лишилось."""
    last = json.loads(LAST.read_text())
    ports = all(active(u) == "active" for u in ("mozok.socket", "mozok-owner.socket", "mozok-agent.socket", "mozok.service"))
    left = [p.name for p in (OPT / "releases").iterdir() if p.name not in KEEP]
    check(name, until(lambda: version() == first, 30) and (OPT / "current").resolve().name == first and last["result"] == want_last and ports and not UNFINISHED.exists() and not left
          and not (UNITS / "mozok-extra.socket").exists() and "# changed" not in (UNITS / "mozok.socket").read_text(),
          (version(), last, ports, left, sh("journalctl", "-u", "mozok-update", "-u", "mozok-recover", "-u", "mozok-rollback", "-n", "25", "--no-pager").stdout, log()))


KEEP = set()
SOCKETS = ("mozok.socket", "mozok-ipv6.socket", "mozok-owner.socket", "mozok-agent.socket")


class Ports:
    """Поки порт ядра вільний, його міг би зайняти агент: у цю мить процесів агентів не має бути."""

    def __init__(self):
        self.free, self.bad, self.stop = 0, [], False
        self.uid = pwd.getpwnam("mozok-agent").pw_uid
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def closed(self):
        with socket.socket() as s:
            return s.connect_ex(("127.0.0.1", 8787)) != 0

    def agents(self):
        out = []
        for p in pathlib.Path("/proc").glob("[0-9]*"):
            try:
                if p.stat().st_uid == self.uid:
                    out.append((p / "cmdline").read_bytes()[:200])
            except OSError:
                pass
        return out

    def watch(self):
        while not self.stop:
            if self.closed():
                got = self.agents()
                if self.closed():
                    self.free += 1
                    self.bad += got
            time.sleep(0.01)

    def end(self):
        self.stop = True
        self.thread.join()
        return self.free


def refused(shop, first):
    """Усе, що не є новим справжнім випуском: нічого не змінюється."""
    r, last = update()
    check("no file for Linux in the release: nothing newer", r.returncode == 0 and last.get("result") == "none", (r, last))
    shop.publish("0.0.1")
    r, last = update()
    check("an older release is not taken", r.returncode == 0 and last["result"] == "none", (r, last))
    for name, more in (("a file with another version inside", {"signed": "99.0.0"}), ("another file under the signature", {"name": "other.tar.gz"})):
        shop.publish("98.0.0", **more)
        r, last = update()
        check(name + " is refused", r.returncode == 1 and last["result"] == "refused" and version() == first, (r, last))
    file = shop.publish("99.0.0")
    with open(file, "r+b") as f:
        f.seek(5000)
        b = f.read(1)
        f.seek(5000)
        f.write(bytes([b[0] ^ 1]))
    r, last = update()
    check("a changed file is refused", r.returncode == 1 and "signature" in last["why"] and version() == first, (r, last))
    shop.key.unlink()
    file = shop.publish("99.0.0")
    r, last = update()
    check("another key is refused", r.returncode == 1 and "signature" in last["why"] and version() == first, (r, last))


def half_way(shop):
    """Почати оновлення й дочекатись, коли вже запущено нову версію, що мовчить."""
    def change(folder):
        core_is(SILENT)(folder)
        other_units(folder)
    shop.publish("99.0.3", change)
    sh("systemctl", "start", "--no-block", "mozok-update.service")
    new = until(lambda: UNFINISHED.exists() and (OPT / "current").resolve().name == "99.0.3" and active("mozok.service") == "active" and active("mozok-extra.socket") == "active", 240)
    time.sleep(3)
    return new


def cut_short(shop, first, reboot):
    """Оновлення обірвалось посередині."""
    new = half_way(shop)
    pid = int(sh("systemctl", "show", "mozok-update", "-p", "MainPID", "--value").stdout)
    if reboot:                       # вимкнення живлення: усе стоїть; далі systemd відкриває сокети
        sh("systemctl", "mask", "--runtime", "mozok-rollback.service")
        os.kill(pid, signal.SIGKILL)
        sh("systemctl", "stop", *[u.name for u in UNITS.glob("mozok*") if u.name != "mozok-rollback.service"])
        sh("systemctl", "unmask", "--runtime", "mozok-rollback.service")
        wants = sh("systemctl", "list-dependencies", "--plain", "sockets.target").stdout
        check("a start of the system begins with the recovery", "mozok-recover.service" in wants and "mozok.socket" in sh("systemctl", "show", "mozok-recover", "-p", "Before").stdout, wants)
        sh("systemctl", "start", "mozok-recover.service", "sockets.target", "mozok.socket", "mozok-owner.socket", "mozok-agent.socket", "mozok.service")
    else:
        os.kill(pid, signal.SIGKILL)
    until(lambda: not UNFINISHED.exists() and active("mozok-rollback.service") != "activating", 120)      # запис зникає раніше, ніж тека нової версії
    check("the update was really cut in the middle", new)
    same("power lost during an update: the old version starts" if reboot else "the updater killed: the old version comes back", first, "interrupted")


def until_reboot(archive):
    """Перша половина справжнього обриву: лишити комп'ютер посеред оновлення. Далі CI вимикає його й вмикає знову."""
    tmp = pathlib.Path(tempfile.mkdtemp())
    top = package.unpack(archive, str(tmp))
    first = json.loads((top / "release.json").read_text())["version"]
    (tmp / "x").write_text("x")
    r = sh(str(top / "python/bin/python3"), str(pathlib.Path(__file__).parent / "sign.py"), str(tmp / "key"), str(tmp / "x"), "1.0.0")
    (top / "setup/source.json").write_text(json.dumps({"url": "http://127.0.0.1:%d" % PORT, "key": r.stdout.strip()}))
    r = sh(str(top / "install"))
    check("installed", r.returncode == 0, r.stderr)
    half_way(Releases(top, tmp))
    check("the computer is left in the middle of an update from " + first, UNFINISHED.exists() and version() is None)


def after_reboot():
    """Друга половина: systemd сам запустив комп'ютер; сюди нічого не підказуємо."""
    first = json.loads(LAST.read_text())["from"]
    KEEP.add(first)
    until(lambda: version() == first, 90)
    same("after a real power cut the old version starts by itself", first, "interrupted")
    when = lambda unit, what: int(sh("systemctl", "show", unit, "-p", what, "--value").stdout)
    check("the files were put back before the sockets opened", 0 < when("mozok-recover", "ExecMainExitTimestampMonotonic") <= when("mozok.socket", "ActiveEnterTimestampMonotonic"),
          sh("journalctl", "-b", "-u", "mozok*", "-n", "60", "--no-pager").stdout)


def main(archive):
    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        tmp.chmod(0o755)
        top = package.unpack(archive, t)
        first = json.loads((top / "release.json").read_text())["version"]
        KEEP.add(first)
        # Ключ разовий, тож потрібен ще до встановлення: його публічна частина їде в самому випуску
        (tmp / "x").write_text("x")
        r = sh(str(top / "python/bin/python3"), str(pathlib.Path(__file__).parent / "sign.py"), str(tmp / "key"), str(tmp / "x"), "1.0.0")
        (top / "setup/source.json").write_text(json.dumps({"url": "http://127.0.0.1:%d" % PORT, "key": r.stdout.strip()}))
        r = sh(str(top / "install"))
        check("the first version is installed", r.returncode == 0, r.stderr + log())
        if r.returncode:
            return
        shop = Releases(top, tmp)
        got = owner_entry.sign_in(check)
        key = (tmp / "key").read_bytes()
        refused(shop, first)
        (tmp / "key").write_bytes(key)

        def both(folder):
            core_is(BROKEN)(folder)
            other_units(folder)
        shop.publish("99.0.2", both)
        begun = time.time()
        r, last = update()
        check("a version that falls is given up at once", r.returncode == 1 and "99.0.2" in r.stderr and time.time() - begun < 200, (r, last))
        same("and the old one is back, with its own units", first, "rolled")
        check("the journal tells about it", until(lambda: journal("99.0.2") == 1, 20), journal("99.0.2"))

        def torn(folder):
            other_units(folder)
            r = json.loads((folder / "release.json").read_text())
            (folder / "release.json").write_text(json.dumps({**r, "units": r["units"] + ["mozok-lost.service"]}))
        shop.publish("99.0.1", torn)
        r, last = update()
        check("a replacement that breaks halfway is undone", r.returncode == 1 and "mozok-lost" in last["why"], (r, last))
        same("and the old version works again", first, "rolled")
        shop.publish("99.0.1", core_is(SHORT))
        r, last = update()
        check("a version that answers and then falls does not stay", r.returncode == 1 and "99.0.1" in r.stderr, (r, last))
        same("the old one is back after it", first, "rolled")
        cut_short(shop, first, reboot=False)
        cut_short(shop, first, reboot=True)

        shop.publish("99.0.4", other_units)
        KEEP.add("99.0.4")
        seen = Ports()
        r, last = update()
        check("while the ports are free, nothing of the agents runs", seen.end() and not seen.bad, (seen.free, seen.bad))
        check("a good version is installed", r.returncode == 0 and last["result"] == "updated" and version() == "99.0.4" and (OPT / "releases" / first).is_dir(), (r, last, log()))
        check("every socket is open, though somebody was knocking all the time", all(active(u) == "active" for u in SOCKETS + ("mozok-extra.socket",)), [active(u) for u in SOCKETS])
        check("the owner is still signed in", got and until(lambda: got[0]("/api/v1/web/me", headers=got[1])[0] == 200, 30))
        r, last = update()
        check("and then there is nothing newer", r.returncode == 0 and last["result"] == "none", (r, last))
        shop.publish("99.0.5", another_socket)
        sh("systemctl", "mask", "--now", "mozok-agent.service")      # власник вимкнув агентів: оновленню це не завада
        r, last = update()
        check("agents that were switched off are no obstacle, even when a socket changes", r.returncode == 0 and last["result"] == "updated" and version() == "99.0.5", (r, last))
        sh("systemctl", "unmask", "mozok-agent.service")
        sh("systemctl", "start", "mozok-agent.socket", "mozok-agent.service")
        shop.publish("99.0.6", another_socket)
        seen = Ports()
        r, last = update()
        check("with the same sockets the port is never free", seen.end() == 0 and r.returncode == 0 and last["result"] == "updated" and active("mozok-agent.service") == "active", (seen.free, r, last))
        check("two versions are kept, not more", sorted(p.name for p in (OPT / "releases").iterdir()) == ["99.0.5", "99.0.6"] and version() == "99.0.6", version())
        r = sh("/usr/local/bin/mozok", "uninstall", "--purge", input="erase\n", stdin=None)
        check("nothing of the updater is left either", r.returncode == 0 and not LAST.parent.exists() and not OPT.exists() and not list(UNITS.glob("mozok*")), r)


def journal(bad):
    """Скільки рядків журналу розповідають про повернення з цієї версії."""
    return sum(1 for p in CORE.rglob("*.jsonl") for line in p.read_text(errors="replace").splitlines() if "update.rollback" in line and bad in line)


if __name__ == "__main__":
    signal.alarm(2400)
    {"--until-reboot": lambda: until_reboot(sys.argv[2]), "--after-reboot": after_reboot}.get(sys.argv[1], lambda: main(sys.argv[1]))()
    print("%d ok, %d fail" % (package.ok, package.fail))
    raise SystemExit(1 if package.fail else 0)

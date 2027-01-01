"""Установник для Linux на чистій машині (AH-318): поставити, увійти власником, пройти майстра, видалити. Лише для CI, від root.

    sudo python3 package.py <mozok-linux-x86_64.tar.gz>

Машина — Ubuntu на GitHub або контейнер Debian із systemd. Python тут системний, тож без нових можливостей мови.
"""
import json
import os
import pathlib
import pty
import pwd
import select
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

import first_setup
import owner_entry

if os.environ.get("GITHUB_ACTIONS") != "true" or os.getuid() != 0:
    raise SystemExit("Лише для одноразової машини CI, від root.")
OPT, CORE, AGENT, KEY = (pathlib.Path(p) for p in ("/opt/mozok", "/var/lib/mozok", "/var/lib/mozok-agent", "/etc/mozok/vault.key"))
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print("ok  ", name)
    else:
        fail += 1
        print("FAIL", name, str(detail)[:2500])


def sh(*argv, **kw):
    kw.setdefault("stdin", subprocess.DEVNULL)
    return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, **kw)


def log(unit="mozok"):
    return sh("journalctl", "-u", unit, "-n", "60", "--no-pager").stdout


def active(unit):
    return sh("systemctl", "is-active", unit).stdout.strip()


def unpack(archive, where):
    """Як звичайна людина з umask 002: власник не root, групі можна писати."""
    with tarfile.open(archive) as z:
        z.extractall(where)
    top = next(pathlib.Path(where).glob("mozok-*"))
    for d, dirs, files in os.walk(top):
        for n in [d] + [os.path.join(d, f) for f in files]:
            if not os.path.islink(n):
                os.chmod(n, os.stat(n).st_mode | 0o020)
                os.chown(n, 65534, 65534)
    return top


def refusals(top):
    r = sh("runuser", "-u", "nobody", "--", str(top / "install"))
    check("without root nothing is installed", r.returncode == 1 and "Root is needed" in r.stderr and not OPT.exists(), r)
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", 8788))
        s.listen()
        r = sh(str(top / "install"))
        check("a taken port is named before anything is changed", r.returncode == 1 and "8788" in r.stderr and not OPT.exists() and not KEY.exists(), r)


def open_folder(top):
    os.chmod("/opt", 0o777)          # так воно на машинах GitHub
    r = sh(str(top / "install"))
    check("a folder anyone can write to is refused", r.returncode == 1 and "chmod 755 /opt" in r.stderr and not OPT.exists() and not KEY.exists(), r)
    os.chmod("/opt", 0o755)


def typed_key(top, wrong, right):
    """Людина за терміналом помилилась у ключі відновлення: установник питає ще раз, а не записує хибний."""
    pid, fd = pty.fork()
    if not pid:
        os.execv(str(top / "install"), ["install"])
    seen, keys = b"", [wrong, right]
    end = time.time() + 180
    while time.time() < end and b"#owner=" not in seen:
        try:
            if select.select([fd], [], [], 1)[0]:
                seen += os.read(fd, 4096)
        except OSError:
            break
        if keys and seen.count(b"Recovery key: ") == 3 - len(keys):
            time.sleep(0.3)                  # getpass викидає набране до запитання
            os.write(fd, keys.pop(0).encode() + b"\n")
    os.write(fd, b"\x03")
    time.sleep(1)
    os.close(fd)
    os.waitpid(pid, 0)
    return seen.decode(errors="replace")


def half_installed(top):
    """Установник обірвано посередині: юніти вже є, сокети відкриті, а Mozok ще не встановлено."""
    units = pathlib.Path("/usr/local/lib/systemd/system")
    units.mkdir(parents=True, exist_ok=True)
    for u in ("mozok.service", "mozok.socket"):
        shutil.copy(str(top / "units" / u), str(units / u))
    sh("systemctl", "daemon-reload")
    sh("systemctl", "start", "mozok.socket")
    check("(the ports are taken by its own sockets)", active("mozok.socket") == "active")


def places():
    bad = [p for p in [OPT, *OPT.rglob("*")] if os.lstat(p).st_uid or os.lstat(p).st_gid or not p.is_symlink() and os.lstat(p).st_mode & (stat.S_IWGRP | stat.S_IWOTH | stat.S_ISUID | stat.S_ISGID)]
    check("the program is root's and nobody else can change it", not bad, bad[:5])
    st = os.stat(KEY)
    check("the key is root's alone", st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o600)
    r = sh("runuser", "-u", "mozok-agent", "--", "ls", str(CORE))
    check("the agents do not see the core's data", r.returncode != 0 and pwd.getpwnam("mozok").pw_uid != pwd.getpwnam("mozok-agent").pw_uid, r)
    units = [u + ".socket" for u in ("mozok", "mozok-owner", "mozok-agent")]
    check("the sockets are open and come back after a reboot", all(active(u) == "active" and sh("systemctl", "is-enabled", u).stdout.strip() == "enabled" for u in units + ["mozok.service"]), [active(u) for u in units])
    v = json.loads((OPT / "current/release.json").read_text())["version"]
    check("the command knows the version", sh("/usr/local/bin/mozok", "version").stdout.strip() == v)


def main(archive):
    with tempfile.TemporaryDirectory() as tmp:
        os.chmod(tmp, 0o755)
        top = unpack(archive, tmp)
        open_folder(top)
        refusals(top)
        r = sh(str(top / "install"))
        check("it installs", r.returncode == 0 and "sudo mozok owner" in r.stdout, r.stdout + r.stderr + log())
        if r.returncode:
            return
        key = KEY.read_text()
        check("the recovery key does not get into the output", key.strip() not in r.stdout + r.stderr)
        places()
        r = sh(str(top / "install"))
        check("a second time it refuses", r.returncode == 1 and "installed already" in r.stderr, r)
        got = owner_entry.sign_in(check)
        if got:
            first_setup.run(got[0], got[1], owner_entry.PIN, AGENT, check, got[2], str(OPT / "current/python/bin/python3"))
        check("agents are on without a word in the settings", "агентів вимкнено" not in log(), log())
        r = sh("/usr/local/bin/mozok", "uninstall", input="no\n", stdin=None)
        check("a refusal changes nothing", r.returncode == 1 and active("mozok") == "active", r)
        r = sh("/usr/local/bin/mozok", "uninstall", input="yes\n", stdin=None)
        check("it goes away, the data and the key stay", r.returncode == 0 and not OPT.exists() and (CORE / "vault.made").exists() and KEY.read_text() == key
              and not list(pathlib.Path("/usr/local/lib/systemd/system").glob("mozok*")) and active("mozok.socket") != "active", r)
        KEY.unlink()
        r = sh(str(top / "install"))
        check("data without their key: a new key is not made", r.returncode == 1 and "recovery key" in r.stderr and not KEY.exists() and not (OPT / "current").exists(), r)
        half_installed(top)
        right = "".join(key.split())             # введений руками, без пробілів
        said = typed_key(top, ("B" if right[0] == "A" else "A") + right[1:], right)
        check("a mistyped key is asked for again", "does not open the passwords" in said and right not in said, said.replace(right, "<key>"))
        check("with the right one the same Mozok comes back, though an installation was cut short before", active("mozok") == "active" and KEY.read_text().strip() == right
              and os.stat(KEY).st_mode & 0o777 == 0o600, said.replace(right, "<key>") + log())
        status = sh("timeout", "5", "/usr/local/bin/mozok", "owner")          # далі команда чекала б браузера
        check("and remembers its owner", "Owner's device" in status.stdout, status)
        r = sh("/usr/local/bin/mozok", "uninstall", "--purge", input="erase\n", stdin=None)
        users = [u.pw_name for u in pwd.getpwall()]
        check("with --purge nothing is left", r.returncode == 0 and not any(os.path.lexists(p) for p in (OPT, CORE, AGENT, KEY.parent, "/usr/local/bin/mozok")) and "mozok" not in users and "mozok-agent" not in users, r)


if __name__ == "__main__":
    main(sys.argv[1])
    print("%d ok, %d fail" % (ok, fail))
    raise SystemExit(1 if fail else 0)

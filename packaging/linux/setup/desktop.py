"""The window's package follows the service (AH-322): the same release, one command for both.

Not a part of the update itself: the service is already up to date when this begins, and a window that could not be
updated is no reason to take the service back. The next `mozok update` tries again.
"""
import os
import pathlib
import subprocess

import fetch
import record
from words import Fail, say, t

PACKAGE, NAME = "mozok-desktop", "mozok-desktop_amd64.deb"
APT = ("apt-get", "install", "-y", "-q", "--no-remove", "--no-install-recommends", "-o", "DPkg::Lock::Timeout=300")
QUIET = {"DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_SUSPEND": "1"}      # needrestart would restart services halfway


def installed() -> str | None:
    """The version of the window on this computer."""
    try:
        r = subprocess.run(["dpkg-query", "-W", "-f", "${db:Status-Abbrev}${Version}", PACKAGE], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    except OSError:                  # no dpkg here
        return None
    return r.stdout[3:].strip() if r.returncode == 0 and r.stdout.startswith("ii") else None


def behind(now: str | None, service: str) -> bool:
    """Never back: the window may belong to a newer Mozok on another computer."""
    try:
        return now is not None and fetch.number(now) < fetch.number(service)
    except ValueError:               # a version somebody built themselves
        return False


def follow(service: str, work: pathlib.Path) -> None:
    now = installed()
    if not behind(now, service):
        return
    try:
        file = fetch.file(NAME, service, fetch.signed(NAME, service), fetch.empty(work))
        def apt(*argv):
            return subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, **QUIET})
        r = apt(*APT, str(file))
        if r.returncode:             # a new dependency, and the lists of packages are old
            apt("apt-get", "update", "-q")
            r = apt(*APT, str(file))
        if r.returncode or installed() != service:
            raise Fail((r.stderr or r.stdout).strip()[-600:])
    except Exception as e:           # noqa: BLE001 - whatever it was, the service works and the update counts
        why = (str(e) or repr(e))[:600]
        say(t(f"Вікно Mozok лишилось версії {now}: {why}", f"Mozok's window is still version {now}: {why}"))
        record.window(now, why)
        return
    say(t(f"Вікно Mozok теж оновлено до {service}.", f"Mozok's window has been updated to {service} as well."))
    record.window(service)

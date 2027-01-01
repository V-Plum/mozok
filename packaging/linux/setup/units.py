"""Mozok's units in systemd."""
import json
import os
import pathlib
import shutil
import time
import urllib.request

from layout import COMMAND, UNITS, release, run
from words import Fail, t

HEALTH = "http://127.0.0.1:8787/health"
MUST = ("mozok.socket", "mozok-owner.socket", "mozok-agent.socket")      # IPv6 may be missing on a computer
ASKED = ("mozok-agent.service", "mozok-update.service", "mozok-rollback.service")      # started by the core, by the command and by its failure, not with the system
WATCH = 15                           # s: how long a new version has to hold
SILENT = 300                         # s: a live core may take its time on a slow computer


def put(place: pathlib.Path) -> None:
    """Exactly the units of this release: those of another one that it does not have are switched off and removed."""
    names = set(release(place)["units"])
    UNITS.mkdir(parents=True, exist_ok=True)
    for old in sorted(UNITS.glob("mozok*.*")):
        if old.name not in names and old.suffix in (".service", ".socket"):
            run("systemctl", "disable", "--now", old.name, ok=True)
            old.unlink()
    for name in sorted(names):
        _place(place / "units" / name, UNITS / name, 0o644)
    COMMAND.parent.mkdir(parents=True, exist_ok=True)
    _place(place / "mozok", COMMAND, 0o755)
    run("systemctl", "daemon-reload")


def _place(src: pathlib.Path, dst: pathlib.Path, mode: int) -> None:
    tmp = dst.with_name("." + dst.name + ".new")
    shutil.copyfile(src, tmp)
    os.chmod(tmp, mode)
    os.replace(tmp, dst)


def enable(place: pathlib.Path) -> None:
    run("systemctl", "enable", *sorted(u for u in release(place)["units"] if u not in ASKED))


def active(name: str) -> bool:
    return run("systemctl", "is-active", name, ok=True).stdout.strip() == "active"


def sockets(place: pathlib.Path) -> dict:
    return {u: (place / "units" / u).read_bytes() for u in release(place)["units"] if u.endswith(".socket")}


def stop() -> None:
    """Close the sockets, whichever release they are of. The agents go first: while the core's ports are free, nobody of theirs is there to take them."""
    there = {p.name for p in UNITS.glob("mozok*.*")}      # systemd refuses to stop a unit it has never heard of
    agents = {"mozok-agent.socket", "mozok-agent.service"} & there
    for some in (agents, {u for u in there if u.endswith(".socket")} - agents | {"mozok.service"} & there):
        if some:
            run("systemctl", "stop", *sorted(some))


def open_sockets(place: pathlib.Path, agents: bool) -> None:
    """agents: without them (the owner may have switched their service off) their socket does not open, and the core works all the same."""
    for u in sorted(sockets(place), key=lambda u: u == "mozok-agent.socket"):      # the core's ports first
        r = run("systemctl", "start", u, ok=True)
        if r.returncode and u in MUST and (agents or u != "mozok-agent.socket"):
            raise Fail(r.stderr.strip()[:600])


def remove() -> None:
    names = sorted(p.name for p in UNITS.glob("mozok*.*") if p.suffix in (".service", ".socket"))
    if names:
        run("systemctl", "disable", "--now", *names)      # in one go: a socket left alone would start its service again
        for n in names:
            (UNITS / n).unlink()
    run("systemctl", "daemon-reload")
    for n in names:
        run("systemctl", "reset-failed", n, ok=True)


def _state(unit: str = "mozok.service") -> dict:
    return dict(x.split("=", 1) for x in run("systemctl", "show", unit, "-p", "ActiveState,NRestarts").stdout.split() if "=" in x)


def _answers() -> str | None:
    """The version the core names, if it answers."""
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(HEALTH, timeout=5) as r:
            return json.loads(r.read(4096)).get("version")
    except (OSError, ValueError, AttributeError):
        return None


def steady(version: str, services: tuple) -> None:
    """An answer is not enough: a version that falls a few seconds later must not count as a good one."""
    first = [_state(u) for u in services]
    end = time.monotonic() + WATCH
    while time.monotonic() < end:
        time.sleep(1)
        for u, was in zip(services, first):
            now = _state(u)
            if now.get("ActiveState") != "active" or now.get("NRestarts") != was.get("NRestarts"):
                raise Fail(t(f"Служба {u} падає. Чому: ", f"The service {u} keeps falling. Why: ") + f"sudo journalctl -u {u} -n 50")
    if _answers() != version and (time.sleep(5) or _answers() != version):      # once may be a slow moment
        raise Fail(t("Ядро Mozok перестало відповідати.", "Mozok's core has stopped answering."))


def wait(version: str) -> None:
    """Until the core answers with this version. One that fell is not waited for."""
    end, falls = time.monotonic() + SILENT, None      # falls: some versions of systemd keep the count of the release before
    while time.monotonic() < end:
        s = _state()
        count = int(s.get("NRestarts") or 0)
        falls = count if falls is None else min(falls, count)
        if s.get("ActiveState") == "failed" or count > falls:
            break
        if _answers() == version:
            return
        time.sleep(1)
    raise Fail(t("Ядро Mozok не запустилось. Чому: sudo journalctl -u mozok -n 50", "Mozok's core did not start. Why: sudo journalctl -u mozok -n 50"))

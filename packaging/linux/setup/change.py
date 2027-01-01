"""Put one installed release in the place of another, and back (AH-318).

`/opt/mozok/recover` is a link to the old release for as long as an update lasts: mozok-recover.service starts from it
after a power cut, mozok-rollback.service when the updater itself falls.
"""
import os
import pathlib
import shutil

import layout
import record
import units
from words import Fail, t


def begin(new: pathlib.Path) -> None:
    """Leave word of what is about to happen. Nothing has changed yet, so this may still fail harmlessly."""
    old = layout.CURRENT.resolve(strict=True)
    layout.link(layout.RECOVER, old)
    record.begin(old.name, new.name)


def forward(new: pathlib.Path) -> None:
    """After `begin`. Returns when the new version works; otherwise the old one is back and Fail says why."""
    old = layout.CURRENT.resolve(strict=True)
    try:
        _start(new, _replace(new, old))
    except Exception as e:           # whatever went wrong, the old version comes back
        why = (str(e) or repr(e))[:600]
        back(why)
        raise Fail(why) from None
    _tell("updated", old, new)
    record.done()
    for p in layout.RELEASES.iterdir():
        if p not in (old, new):
            shutil.rmtree(p, ignore_errors=True)


def back(why: str = "", boot: bool = False) -> bool:
    """Bring back the version an unfinished update started from; False: there is nothing to bring back.

    why: the new one did not work; empty - the update was cut short. boot: the system is starting, and systemd will
    start Mozok itself after this. Until `done` a failure here is not the end: the next try starts from the beginning.
    """
    r = record.unfinished()
    if not r:
        return False
    old, new = layout.RELEASES / r["from"], layout.RELEASES / r["to"]
    layout.release(old)
    _tell("rolled" if why else "interrupted", old, new, why)      # first: the old core reads it when it starts
    if shutil.disk_usage(layout.OPT).free < 64 * 2 ** 20:      # going back needs a little room itself
        shutil.rmtree(new, ignore_errors=True)
    if boot:
        _files(old)
    else:
        agents = _replace(old, new)
        try:
            _start(old, agents)
        except Fail as e:            # it was tried, and trying once more would change nothing
            _tell("broken", old, new, f"{why}\n{e}".strip()[:900])
            record.done()
            raise
    record.done()
    shutil.rmtree(new, ignore_errors=True)
    return True


def _tell(result: str, old: pathlib.Path, new: pathlib.Path, why: str = "") -> None:
    try:
        record.tell(result, old.name, new.name, why)
    except OSError as e:             # a full disk must not keep the old version from coming back
        print(f"{result}: {e}", flush=True)


def _files(place: pathlib.Path) -> None:
    layout.switch(place)
    units.put(place)
    units.enable(place)
    os.sync()


def _replace(place: pathlib.Path, before: pathlib.Path) -> bool:
    """Everything up to the start of the core; → did the agents' service work before this."""
    agents = units.active("mozok-agent.service")
    try:
        other = units.sockets(place) != units.sockets(before)
    except (OSError, Fail):          # the other release is damaged: take it that they differ
        other = True
    if other:                        # systemd opens a socket anew only when its service is not running
        units.stop()
    _files(place)
    return agents


def _start(place: pathlib.Path, agents: bool) -> None:
    """agents: they worked before, so they have to work now. If they did not, that is no reason to give a version up."""
    version = layout.release(place)["version"]
    # The closed sockets open in the same step, through Wants= of the service: opened one by one, the first visitor would start
    # the core, and systemd opens no more sockets for a service that is running.
    layout.run("systemctl", "restart", "mozok.service")
    units.wait(version)
    r = layout.run("systemctl", "restart", "mozok-agent.service", ok=not agents)      # after the core: until it has started, the ports are not all held
    if r.returncode:
        print("mozok-agent.service:", r.stderr.strip()[:600], flush=True)
    units.steady(version, ("mozok.service", "mozok-agent.service") if agents else ("mozok.service",))
    closed = [u for u in units.MUST if not units.active(u) and (agents or u != "mozok-agent.socket")]
    if closed:
        raise Fail(t("Не відкрито: ", "Not open: ") + ", ".join(closed))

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


def forward(new: pathlib.Path) -> None:
    """Returns when the new version works; otherwise the old one is back and Fail says why."""
    old = layout.CURRENT.resolve(strict=True)
    layout.link(layout.RECOVER, old)
    record.begin(old.name, new.name)
    try:
        _use(new, old)
    except Exception as e:           # whatever went wrong, the old version comes back
        why = (str(e) or repr(e))[:600]
        back(why)
        raise Fail(why) from None
    record.tell("updated", old.name, new.name)
    record.done()
    for p in layout.RELEASES.iterdir():
        if p not in (old, new):
            shutil.rmtree(p, ignore_errors=True)


def back(why: str = "", boot: bool = False) -> bool:
    """Bring back the version an unfinished update started from. why: the new one did not work; empty - the update was cut short. boot: the system is
    starting, and systemd will start Mozok itself after this. False: there is nothing to bring back."""
    r = record.unfinished()
    if not r:
        return False
    old, new = layout.RELEASES / r["from"], layout.RELEASES / r["to"]
    layout.release(old)
    record.tell("rolled" if why else "interrupted", old.name, new.name, why)      # first: the old core reads it when it starts
    try:
        _files(old) if boot else _use(old, new)
    except Fail as e:
        if layout.CURRENT.resolve() == old:      # its files are in place and it still does not work: repeating the same would change nothing
            record.tell("broken", old.name, new.name, f"{why}\n{e}".strip()[:900])
            record.done()
        raise
    record.done()
    shutil.rmtree(new, ignore_errors=True)
    return True


def _files(place: pathlib.Path) -> None:
    layout.switch(place)
    units.put(place)
    units.enable(place)


def _use(place: pathlib.Path, before: pathlib.Path) -> None:
    sockets = units.sockets(place) != units.sockets(before)
    agents = units.active("mozok-agent.service")
    if sockets:                      # systemd opens a socket anew only when its service is not running
        units.stop(before)
    _files(place)
    if sockets:
        units.open_sockets(place)
    layout.run("systemctl", "restart", "mozok.service")
    units.wait(layout.release(place)["version"])
    if agents:                       # after the core: until it has started, the ports are not all held
        layout.run("systemctl", "restart", "mozok-agent.service")
    closed = [u for u in units.MUST if not units.active(u)]
    if closed:
        raise Fail(t("Не відкрито: ", "Not open: ") + ", ".join(closed))
    os.sync()

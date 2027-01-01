"""What the updater remembers, in /var/lib/mozok-update (root writes, everybody may read).

    unfinished.json   {from, to}: an update has begun and has not ended; whoever finds it brings `from` back
    last.json         {at, result, from, to, why}: how the last one ended; the command and the core show it
"""
import fcntl
import json
import os
import pathlib
import time

from words import Fail, t

DIR = pathlib.Path("/var/lib/mozok-update")
UNFINISHED, LAST = DIR / "unfinished.json", DIR / "last.json"
RESULTS = ("none", "updated", "refused", "rolled", "interrupted", "broken")
# refused: nothing was touched; rolled: the new version did not start; interrupted: the update was cut short;
# broken: the old version did not start again either


def alone(wait: bool = True):
    """One at a time; held until the returned file is closed."""
    f = open("/run/mozok-update.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        raise Fail(t("Mozok саме оновлюється, встановлюється або видаляється. Дочекайтесь кінця.", "Mozok is being updated, installed or removed right now. Wait for it to end.")) from None
    return f


def _flush(path: pathlib.Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def folder() -> None:
    DIR.mkdir(mode=0o755, exist_ok=True)
    os.chmod(DIR, 0o755)


def _write(path: pathlib.Path, what: dict) -> None:
    folder()
    tmp = path.with_name("." + path.name)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(what, f)
        f.flush()
        os.fchmod(f.fileno(), 0o644)
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _flush(DIR)


def begin(old: str, new: str) -> None:
    _write(UNFINISHED, {"from": old, "to": new})


def unfinished() -> dict | None:
    try:
        return json.loads(UNFINISHED.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def tell(result: str, old: str = "", new: str = "", why: str = "") -> None:
    _write(LAST, {"at": time.time(), "result": result, "from": old, "to": new, "why": why})


def window(version: str, why: str = "") -> None:
    """Add to the outcome what became of the window's package (desktop.py); why - it was not updated."""
    _write(LAST, {**last(), "window": version, "window_why": why})


def done() -> None:
    """Nothing is left to do. Always after `tell`: until then the next start has to bring the old version back."""
    UNFINISHED.unlink(missing_ok=True)
    _flush(DIR)


def last() -> dict:
    try:
        return json.loads(LAST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}

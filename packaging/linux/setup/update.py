"""What mozok-update.service runs: look for a newer release, check it, put it in place or bring the old one back (AH-318)."""
import os
import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import change                        # noqa: E402
import desktop                       # noqa: E402
import fetch                         # noqa: E402
import layout                        # noqa: E402
import record                        # noqa: E402
import server                        # noqa: E402
from words import Fail, main, say, t      # noqa: E402

WORK = record.DIR / "work"


def update(argv: list[str]) -> int:
    py = HERE.parent / "python/bin/python3"
    if sys.executable != str(py):    # through `current` Python would take its libraries from the other release halfway
        os.execv(py, [str(py), "-I", "-B", "-X", "utf8", str(HERE / "update.py")])
    record.folder()
    lock = record.alone()            # noqa: F841 - until the process ends
    if change.back():                # one that was cut short and not put right: this release may have just been removed
        again = layout.CURRENT.resolve(strict=True)
        os.execv(again / "python/bin/python3", [str(again / "python/bin/python3"), "-I", "-B", "-X", "utf8", str(again / "setup/update.py")])
    now = layout.installed()
    new = None
    try:
        found = fetch.newer(now)
        if not found:
            say(t(f"Новішої версії немає: працює {now}.", f"There is no newer version: {now} is running."))
            record.tell("none", now)
            desktop.follow(now, WORK)
            return 0
        new, sig = found
        say(f"{now} → {new}")
        server.space(layout.OPT, record.DIR)
        src = fetch.get(new, sig, fetch.empty(WORK))
        fetch.try_out(src)
        place = layout.put(src)
        change.begin(place)
    except Exception as e:
        record.tell("refused", now, new or "", str(e)[:600])
        raise
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
    change.forward(place)
    say(t(f"Mozok оновлено до {new}.", f"Mozok has been updated to {new}."))
    try:
        desktop.follow(new, WORK)
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
    return 0


if __name__ == "__main__":
    main(update)

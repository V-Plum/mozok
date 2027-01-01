"""sudo ./install - the first installation on this server (AH-318)."""
import os
import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))        # python -I does not look next to the script

import fetch                         # noqa: E402
import layout                        # noqa: E402
import record                        # noqa: E402
import server                        # noqa: E402
import units                         # noqa: E402
import vault_key                     # noqa: E402
from words import WINDOW, Fail, main, say, t      # noqa: E402


def install(argv: list[str]) -> int:
    if set(argv) - ({"--window", "--uk"} if WINDOW else set()):
        print("sudo ./install")
        return 2
    src = HERE.parent
    new = layout.release(src)["version"]
    server.check()
    now = layout.installed()
    if now:
        raise Fail(t(f"Mozok {now} уже встановлено.", f"Mozok {now} is installed already."))
    lock = record.alone(wait=False)      # noqa: F841 - until the process ends
    units.remove()                   # an installation that was cut short: its own sockets would look like a taken port
    server.ports()
    fetch.try_out(src)
    say(t(f"Встановлюю Mozok {new}…", f"Installing Mozok {new}…"))
    server.users()
    place = layout.put(src)
    vault_key.ensure(place, sys.stdin.isatty())
    shutil.rmtree(record.DIR, ignore_errors=True)      # of a Mozok that was here before: its releases are gone
    layout.link(layout.RECOVER, place)
    units.put(place)
    units.enable(place)
    os.sync()
    layout.switch(place)             # the last one: from here on Mozok counts as installed
    run = layout.run("systemctl", "start", "mozok.service", ok=True)
    if run.returncode:
        raise Fail(run.stderr.strip()[:600])
    units.wait(new)
    say(t("Mozok працює. Далі налаштовують його з браузера.", "Mozok is running. The rest is set up from a browser."))
    if WINDOW:                       # the password has been given: let the window in right away
        os.execv(layout.COMMAND, ["mozok", "window", *(a for a in argv if a == "--uk")])
    if sys.stdin.isatty():
        sys.stdout.flush()
        os.execv(layout.COMMAND, ["mozok", "owner"])
    say(t("Посилання для браузера власника: sudo mozok owner", "A link for the owner's browser: sudo mozok owner"))
    return 0


if __name__ == "__main__":
    main(install)

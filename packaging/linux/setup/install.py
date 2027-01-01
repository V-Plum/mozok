"""sudo ./install - the first installation on this server (AH-318)."""
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))        # python -I does not look next to the script

import layout                        # noqa: E402
import server                        # noqa: E402
import units                         # noqa: E402
import vault_key                     # noqa: E402
from words import Fail, main, say, t      # noqa: E402

TRY = "import aihome_cc, cryptography, duckdb, keyring, numpy, starlette, uvicorn, yaml"


def install(argv: list[str]) -> int:
    if argv:
        print("sudo ./install")
        return 2
    src = HERE.parent
    new = layout.release(src)["version"]
    server.check()
    now = layout.installed()
    if now:
        raise Fail(t(f"Mozok {now} уже встановлено.", f"Mozok {now} is installed already."))
    server.ports()
    r = subprocess.run([sys.executable, "-I", "-B", "-c", f"import sys; sys.path.insert(0, {str(src / 'core')!r}); {TRY}"], capture_output=True, text=True)
    if r.returncode:                 # the processor or the system is too old for a library: nothing has been changed yet
        raise Fail(t("Mozok на цьому комп'ютері не запускається: ", "Mozok does not run on this computer: ") + (r.stderr.strip().splitlines() or [f"код {r.returncode}"])[-1][:300])
    say(t(f"Встановлюю Mozok {new}…", f"Installing Mozok {new}…"))
    server.users()
    vault_key.ensure(sys.stdin.isatty())
    place = layout.put(src)
    layout.switch(place)
    units.put(place)
    units.enable(place)
    run = layout.run("systemctl", "start", "mozok.service", ok=True)
    if run.returncode:
        raise Fail(run.stderr.strip()[:600])
    units.wait(new)
    say(t("Mozok працює. Далі налаштовують його з браузера.", "Mozok is running. The rest is set up from a browser."))
    if sys.stdin.isatty():
        sys.stdout.flush()
        os.execv(layout.COMMAND, ["mozok", "owner"])
    say(t("Посилання для браузера власника: sudo mozok owner", "A link for the owner's browser: sudo mozok owner"))
    return 0


if __name__ == "__main__":
    main(install)

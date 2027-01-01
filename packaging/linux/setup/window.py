"""mozok window - lets Mozok's window on this computer in as the owner (AH-322).

The window runs it through pkexec: whoever knows an administrator's password is the owner, as with `sudo mozok owner`.
It talks to the window alone, one JSON object a line:

    us:      {"pin": true}                                 is there a PIN already
    window:  {"pin": null} or {"pin": "..."}               a new PIN; a must where there is none
    us:      {"url": ..., "secret": ..., "ca": ...}        the link, and the fingerprint of the certificate to trust
    us:      {"state": "in"} or {"state": "gone"}          how it ended
    us:      {"error": ...}                                why not

The secret goes through this pipe and nowhere else, so the core asks for no digits. If the window goes away, the link dies.
"""
import json
import select
import socket
import sys

PATH = "/run/mozok-owner.sock"


def tell(**what) -> None:
    sys.stdout.write(json.dumps(what, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def answer(file) -> dict:
    """One line of JSON; nothing - the other side has closed."""
    line = file.readline(8192)
    if not line:
        raise EOFError
    got = json.loads(line)
    if not isinstance(got, dict):
        raise ValueError("JSON")
    return got


def enter(talk, hear, gone) -> int:
    """talk - a question to the core, hear - a line from the window, gone - has the window left."""
    def good(got: dict) -> dict:
        if got.get("error"):
            raise OSError(got["error"])
        return got
    has = bool(good(talk(do="status"))["pin"])
    tell(pin=has)
    pin = hear().get("pin")
    got = good(talk(do="invite", window=True, pin=pin))
    tell(url=got["url"], secret=got["secret"], ca=got["ca"])
    state = ""
    while state not in ("in", "gone"):
        if gone():
            return 1
        state = good(talk(do="wait", state=state))["state"]
    tell(state=state)
    return 0 if state == "in" else 1


def main() -> int:
    lang = "uk" if "--uk" in sys.argv[1:] else "en"      # pkexec does not hand the language over on every system
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(60)
            s.connect(PATH)
            file = s.makefile("rb")

            def talk(**ask):
                s.sendall(json.dumps({**ask, "lang": lang}).encode() + b"\n")
                return answer(file)
            return enter(talk, lambda: answer(sys.stdin), lambda: bool(select.select([sys.stdin], [], [], 0)[0]))
    except EOFError:
        pass
    except (OSError, ValueError) as e:
        try:
            tell(error=str(e))
        except OSError:
            pass
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

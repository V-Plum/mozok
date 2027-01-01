"""Two languages and questions in the console. Standard library only: everything in this folder runs as root."""
import os
import sys

import talk

WINDOW = "--window" in sys.argv[1:]      # Mozok's window is on the other side, not a person (talk.py)
UK = "--uk" in sys.argv[1:] or "uk" in (os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or "").lower()[:2]


class Fail(Exception):
    """Why it cannot be done; the text is for a person."""


def t(uk: str, en: str) -> str:
    return uk if UK else en


def say(text: str = "") -> None:
    if not WINDOW:
        print(text, flush=True)
    elif text:
        talk.tell(say=text)


def ask(question: str) -> str:
    try:
        return input(question).strip()
    except EOFError:
        raise Fail(t("Відповіді немає: потрібен термінал.", "There is no answer: a terminal is needed.")) from None


def yes(question: str) -> bool:
    while True:
        a = ask(question + t(" [так/ні]: ", " [yes/no]: ")).lower()
        if a in ("так", "т", "yes", "y"):
            return True
        if a in ("ні", "н", "no", "n"):
            return False


def main(fn) -> None:
    """Run a command: a refusal is one line, not a traceback."""
    try:
        raise SystemExit(fn(sys.argv[1:]))
    except Fail as e:
        if WINDOW:
            talk.tell(error=str(e))
        print(e, file=sys.stderr)
    except KeyboardInterrupt:
        print()
    raise SystemExit(1)

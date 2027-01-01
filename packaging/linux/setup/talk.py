"""The installer's words when Mozok's window runs it (AH-322): one JSON object a line, as in window.py.

    us:      {"say": text}                       what is going on
    us:      {"key": key}                        the new recovery key, for the person to keep
    us:      {"ask": "key", "wrong": false}      the recovery key of the passwords that are here already
    window:  {"key": key}
    us:      {"error": text}                     why it did not work

If the window goes away, the installation goes on to its end: half of one would be worse.
"""
import json
import sys


def tell(**what) -> None:
    try:
        sys.stdout.write(json.dumps(what, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except OSError:
        pass


def key(wrong: bool) -> str | None:
    """None - nobody is there to answer."""
    tell(ask="key", wrong=wrong)
    try:
        got = json.loads(sys.stdin.readline(4096) or "{}")
    except (OSError, ValueError):
        return None
    k = got.get("key") if isinstance(got, dict) else None
    return k if isinstance(k, str) and k else None

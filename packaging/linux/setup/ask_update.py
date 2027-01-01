"""sudo mozok update [--yes] - ask mozok-update.service for it and say how it ended (AH-318).

The work is done by the service: closing the terminal does not cut it short.
"""
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import layout                        # noqa: E402
import record                        # noqa: E402
from words import Fail, main, say, t, yes      # noqa: E402

UNIT = "mozok-update.service"


def told(r: dict) -> str:
    old, new, why = (str(r.get(k) or "") for k in ("from", "to", "why"))
    return {
        "none": t(f"Новішої версії немає: працює {old}.", f"There is no newer version: {old} is running."),
        "updated": t(f"Mozok оновлено до {new}.", f"Mozok has been updated to {new}."),
        "refused": t(f"Не оновлено, працює {old}. {why}", f"Not updated, {old} is running. {why}"),
        "rolled": t(f"Версія {new} не запрацювала, тож повернуто {old}. {why}", f"Version {new} did not work, so {old} is back. {why}"),
        "interrupted": t(f"Оновлення до {new} перервалось, повернуто {old}.", f"The update to {new} was cut short, {old} is back."),
        "broken": t(f"Версія {new} не запрацювала, і {old} після повернення теж. {why}", f"Version {new} did not work, and neither did {old} once it was back. {why}"),
    }.get(r.get("result"), t("Оновлення не відбулось.", "The update did not happen."))


def ask(argv: list[str]) -> int:
    if set(argv) - {"--yes"}:
        print("sudo mozok update [--yes]")
        return 2
    if os.geteuid() != 0:
        raise Fail(t("Потрібні права root: sudo mozok update", "Root is needed: sudo mozok update"))
    if not argv and not yes(t("Якщо є новіша версія, Mozok перезапуститься, а робота агентів перерветься. Продовжити?",
                              "If there is a newer version, Mozok will restart and the agents' work will be interrupted. Go on?")):
        return 1
    before = record.last().get("at")
    say(t("Оновлюю, це кілька хвилин. Термінал можна закрити.", "Updating, this takes a few minutes. The terminal may be closed."))
    layout.run("systemctl", "start", UNIT, ok=True)      # waits for the end
    layout.run("systemctl", "start", "mozok-rollback.service", ok=True)      # if it fell: the old version is being brought back, wait for that too
    r = record.last()
    if r.get("at") == before:
        raise Fail(t("Оновлення не відбулось. Чому: ", "The update did not happen. Why: ") + f"sudo journalctl -u {UNIT} -n 50")
    print(told(r), file=sys.stdout if r["result"] in ("none", "updated") else sys.stderr)
    if r.get("window_why"):
        print(t(f"Вікно Mozok лишилось версії {r['window']}: {r['window_why']}", f"Mozok's window is still version {r['window']}: {r['window_why']}"), file=sys.stderr)
    elif r.get("window"):
        print(t("Вікно Mozok теж оновлено.", "Mozok's window has been updated as well."))
    return 0 if r["result"] in ("none", "updated") else 1


if __name__ == "__main__":
    main(ask)

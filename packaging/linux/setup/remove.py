"""sudo mozok uninstall [--purge] - take Mozok off this server (AH-318)."""
import os
import pathlib
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import desktop                       # noqa: E402
import layout                        # noqa: E402
import record                        # noqa: E402
import units                         # noqa: E402
from words import Fail, ask, main, say, t, yes      # noqa: E402


def uninstall(argv: list[str]) -> int:
    if set(argv) - {"--purge"}:
        print("sudo mozok uninstall [--purge]")
        return 2
    if os.geteuid() != 0:
        raise Fail(t("Потрібні права root: sudo mozok uninstall", "Root is needed: sudo mozok uninstall"))
    if argv:
        word = t("стерти", "erase")
        say(t("Буде стерто програму, усі налаштування, паролі, історію та все, що агенти зберегли на цьому сервері. Повернути це можна буде лише з копії.",
              "The program, all settings, passwords, history and everything the agents have saved on this server will be erased. Only a backup can bring it back."))
        if ask(t(f"Щоб підтвердити, введіть «{word}»: ", f"To confirm, type “{word}”: ")) != word:
            say(t("Нічого не змінено.", "Nothing has been changed."))
            return 1
    elif not yes(t("Видалити Mozok із цього сервера? Дані й ключ до паролів залишаться.", "Remove Mozok from this server? The data and the key to the passwords stay.")):
        return 1
    lock = record.alone(wait=False)      # noqa: F841 - until the process ends
    units.remove()
    if argv:
        for d in (layout.CORE, layout.AGENT, layout.ETC):
            if os.path.lexists(d):
                shutil.rmtree(d)     # does not follow links
        for user in ("mozok-agent", "mozok"):
            r = layout.run("userdel", user, ok=True)
            if r.returncode not in (0, 6):      # 6: there is no such user
                say(t(f"Користувача {user} не видалено: ", f"The user {user} was not removed: ") + r.stderr.strip()[:300])
    shutil.rmtree(record.DIR, ignore_errors=True)
    shutil.rmtree(layout.OPT)        # almost the last: this very program lies there
    layout.COMMAND.unlink(missing_ok=True)
    say(t("Mozok видалено.", "Mozok has been removed.") if argv else
        t(f"Mozok видалено. Дані лишились у {layout.CORE} і {layout.AGENT}, ключ — у {layout.ETC}.", f"Mozok has been removed. The data are still in {layout.CORE} and {layout.AGENT}, the key in {layout.ETC}."))
    if desktop.installed():
        say(t("Вікно Mozok — окремий пакет, він лишився: sudo apt remove mozok-desktop", "Mozok's window is a package of its own, and it is still here: sudo apt remove mozok-desktop"))
    return 0


if __name__ == "__main__":
    main(uninstall)

"""Точка входу: python -m aihome_cc  (або через run.pyw під pythonw)."""
from __future__ import annotations
import sys



def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    config_path = None
    if "--config" in argv:
        config_path = argv[argv.index("--config") + 1]
    # AH-261: ядро, що не піднялось (зламаний імпорт після оновлення, зіпсований конфіг), лишає запис «чому» —
    # під pythonw помилки більше ніде не видно. Запис читає оболонка; вдалий запуск його прибирає.
    try:
        from .core import AppCore
        core = AppCore(config_path)
    except Exception as e:                    # SystemExit (порт зайнятий) і переривання — не падіння
        _note(e)
        raise
    core.run_forever()


def _note(error) -> None:
    """Запис про падіння на старті. Сам нічого не кидає: зламаним може бути що завгодно, і власні модулі теж."""
    try:
        from . import __version__
    except Exception:
        __version__ = ""
    try:
        import os
        import pathlib
        from . import startup
        try:
            from . import paths
            state = paths.STATE
        except Exception:                     # не імпортується навіть paths (немає yaml): теку беремо з оточення
            state = pathlib.Path(os.environ.get("MOZOK_DATA") or ".") / "state"
        startup.note_crash(state / "core_crash.json", error, __version__, "start")
    except Exception:
        pass


if __name__ == "__main__":
    main()

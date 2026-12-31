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
    from . import __version__, paths, startup
    crash = paths.STATE / "core_crash.json"
    try:
        from .core import AppCore
        core = AppCore(config_path)
    except SystemExit:
        raise                                 # порт зайнятий: це не падіння, код виходу каже сам
    except BaseException as e:
        startup.note_crash(crash, e, __version__, "start")
        raise
    core.run_forever()


if __name__ == "__main__":
    main()

"""Точка входу: python -m aihome_cc  (або через run.pyw під pythonw)."""
from __future__ import annotations
import sys

from .core import AppCore


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    config_path = None
    if "--config" in argv:
        config_path = argv[argv.index("--config") + 1]
    AppCore(config_path).run_forever()


if __name__ == "__main__":
    main()

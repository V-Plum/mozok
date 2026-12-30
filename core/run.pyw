"""Запуск ядра без вікна (pythonw run.pyw). З консоллю — python -m aihome_cc з цієї теки.

Де дані, каже MOZOK_DATA; типово %LOCALAPPDATA%\\MozokData (див. aihome_cc/paths.py).
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from aihome_cc.__main__ import main  # noqa: E402

if __name__ == "__main__":
    main()

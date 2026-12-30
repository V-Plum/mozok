"""Структурований лог у файл (ротація). Під pythonw консолі нема — тому файл."""
from __future__ import annotations
import logging
import logging.handlers
import pathlib


def setup(log_dir: pathlib.Path, level: str = "INFO") -> logging.Logger:
    log_dir = pathlib.Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("aihome_cc")
    logger.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    logger.handlers.clear()

    fmt = logging.Formatter(
        "%(asctime)s  %(levelname)-7s  %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    fh = logging.handlers.RotatingFileHandler(
        log_dir / "control_center.log", maxBytes=2_000_000, backupCount=7,
        encoding="utf-8",
    )
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    # Консоль — корисно при ручному запуску (python -m); під pythonw просто в нікуди.
    ch = logging.StreamHandler()
    ch.setFormatter(fmt)
    logger.addHandler(ch)
    return logger

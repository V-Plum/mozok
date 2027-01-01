"""Чого в демо зробити не можна (AH-299): те, що вийшло б за межі вигаданого дому на справжній комп'ютер.

Решту небезпечного підмінено (demo.py). Тут — справжні виконавці, які лишаються собою: копії працюють лише всередині
теки демо, доступу з мережі й бота Telegram у демо немає.
"""
from __future__ import annotations
import pathlib

FOLDER = "У демо копії працюють лише всередині теки демо: справжніх файлів воно не торкається."
CLOSED = "У демо це вимкнено: воно не виходить за межі цього комп'ютера. Спробуйте у справжньому Mozok."
TEXTS = {FOLDER: "In the demo, backups work only inside the demo folder: it does not touch real files.",
         CLOSED: "This is switched off in the demo: it stays inside this computer. Try it in the real Mozok."}


def within(data: pathlib.Path, *places) -> bool:
    root = data.resolve()
    try:
        return all(pathlib.Path(p).is_absolute() and pathlib.Path(p).resolve().is_relative_to(root) for p in places)
    except (OSError, ValueError, TypeError):
        return False


def install(data: pathlib.Path) -> None:
    """До того, як ядро створить ці об'єкти."""
    from aihome_cc import backups, i18n, onboarding, telegram, web_access
    i18n.EN.update(TEXTS)

    def target(dest) -> None:
        if not isinstance(dest, dict) or dest.get("kind") == "ssh" or not within(data, dest.get("path")):
            raise backups.BackupError(FOLDER)

    save, probe = backups.Backups.save_record, backups.Backups.probe_raw

    def save_record(self, raw, *a, **kw):
        src = raw.get("sources") if isinstance(raw, dict) else None
        if not isinstance(src, list) or not within(data, *src):
            raise backups.BackupError(FOLDER)
        target(raw.get("dest"))
        return save(self, raw, *a, **kw)

    def probe_raw(self, dest):
        target(dest)
        return probe(self, dest)
    backups.Backups.save_record, backups.Backups.probe_raw = save_record, probe_raw

    def no_network(self, *_a, **_kw):
        raise web_access.WebAccessError(CLOSED)
    web_access.WebAccess.configure = no_network

    def no_bot(self, *_a, **_kw):
        raise telegram.TelegramError(CLOSED)
    telegram.TelegramSettings.save = no_bot
    onboarding.Onboarding.telegram = no_bot

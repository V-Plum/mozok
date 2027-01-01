"""Чого в демо зробити не можна (AH-299): те, що вийшло б за межі вигаданого дому на справжній комп'ютер.

Решту небезпечного підмінено (demo.py). Тут — справжні виконавці, які лишаються собою: копії працюють лише всередині
теки демо, доступу з мережі й бота Telegram у демо немає, а встановленого Codex воно не бачить: інакше ядро запускало б його
під підпискою людини, щоб дізнатись моделі й ліміти.
"""
from __future__ import annotations
import pathlib

FOLDER = "У демо копії працюють лише всередині теки демо: справжніх файлів воно не торкається."
CLOSED = "У демо це вимкнено. Спробуйте у справжньому Mozok."
TEXTS = {FOLDER: "In the demo, backups work only inside the demo folder: it does not touch real files.",
         CLOSED: "This is switched off in the demo. Try it in the real Mozok."}


def within(data: pathlib.Path, *places) -> bool:
    root = data.resolve()
    try:
        return all(pathlib.Path(p).is_absolute() and pathlib.Path(p).resolve().is_relative_to(root) for p in places)
    except (OSError, ValueError, TypeError):
        return False


def install(data: pathlib.Path) -> None:
    """До того, як ядро створить ці об'єкти."""
    from aihome_cc import agents, backups, chats, codex_cli, i18n, onboarding, telegram, web_access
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

    agents.codex_exe = lambda *_a, **_kw: None
    codex_cli.CodexCli.exe = lambda _self: None
    create = chats.ChatRegistry.create

    def only_made_up(self, *a, **kw):
        if kw.get("provider") == "codex":
            raise chats.ChatError(CLOSED)
        return create(self, *a, **kw)
    chats.ChatRegistry.create = only_made_up

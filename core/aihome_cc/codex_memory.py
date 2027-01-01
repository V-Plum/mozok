"""Пам'ять Codex (AH-347): чи ввімкнена вона і де лежить.

Codex веде пам'ять інакше за Claude Code: типово вимкнена (features.memories), а ввімкнена — сам складає зведення з минулих розмов у
теці `memories` і сам його переписує, коли вважає за потрібне. Правка людини там не втрималась би, тож Mozok не вдає, що нею можна
керувати: сторінка каже, як воно є. Сталі побажання для Codex — у файлі AGENTS.md."""
from __future__ import annotations
import os
import pathlib
import time

from .codex_rpc import RpcError, Session

KEEP = 60.0                      # с: сторінка перечитує пам'ять щоразу, як вікно дістає фокус


class CodexMemory:
    def __init__(self, cli, separate: bool = False, mono=time.monotonic):
        """separate — агенти мають власного користувача ОС: шлях у чужому профілі людині нічого не скаже."""
        self._cli, self._separate, self._mono = cli, separate, mono
        self._at, self._have = -1e9, None

    def describe(self) -> dict | None:
        """{on, folder}; on=None — Codex не сказав. None — Codex на комп'ютері немає."""
        exe = self._cli.exe() if self._cli is not None else None
        if not exe:
            return None
        if self._have is None or self._mono() - self._at > KEEP:
            on = None
            try:
                with Session(self._cli._spawn, exe, 15.0) as s:
                    cfg = (s.call("config/read", {"cwd": None, "includeLayers": False}) or {}).get("config")
                if isinstance(cfg, dict):
                    features = cfg.get("features")
                    on = isinstance(features, dict) and features.get("memories") is True
            except (RpcError, OSError):
                pass
            home = pathlib.Path(os.environ.get("CODEX_HOME") or pathlib.Path.home() / ".codex")
            self._have, self._at = {"on": on, "folder": "" if self._separate else str(home / "memories")}, self._mono()
        return dict(self._have)

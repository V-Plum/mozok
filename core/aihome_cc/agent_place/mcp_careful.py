"""Заміна сервера MCP, яку не губить обрив (AH-329). Працює на боці агентів.

`claude` не вміє змінити сервер: Mozok вилучає старий запис і додає новий. Між цими двома кроками процес можуть убити (ядро зникло,
час вийшов), а ключі сервера є лише в тому записі. Тому він лежить у файлі 0600 поруч зі станом агентів, доки сервер не на місці.
"""
from __future__ import annotations
import json
import os

from .. import paths
from ..mcp_servers import McpError, McpRegistry

FILE = paths.STATE / "mcp_change.json"
TRIES = 3                            # claude щоразу відмовляє повернути старий запис — далі його не тримаємо


class Careful(McpRegistry):
    def _swap(self, name: str, scope: str, old: dict, new: dict) -> None:
        try:
            self._note(name, scope, old, 0)
        except OSError as e:
            raise McpError(f"Зміну не почато: {e.strerror or e}") from e
        try:
            super()._swap(name, scope, old, new)
        except McpError:             # старого запису немає на місці — ще спробуємо повернути (TRIES разів)
            if self._there(name, scope):
                FILE.unlink(missing_ok=True)
            raise
        FILE.unlink(missing_ok=True)

    def _there(self, name: str, scope: str) -> bool:
        return self._definitions().get(name, ("",))[0] == scope      # та сама назва в іншій області — не той сервер, що зник

    @staticmethod
    def _note(name: str, scope: str, old: dict, tries: int) -> None:
        tmp = FILE.with_suffix(".tmp")
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump({"name": name, "scope": scope, "old": old, "tries": tries}, f)
        os.replace(tmp, FILE)

    def recover(self) -> None:
        """Повернути сервер, заміна якого обірвалась."""
        try:
            was = json.loads(FILE.read_text(encoding="utf-8"))
            name, scope, old, tries = was["name"], was["scope"], was["old"], was["tries"]
            if not (isinstance(name, str) and scope in self.SCOPES and isinstance(old, dict) and isinstance(tries, int)):
                raise ValueError("не той файл")
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError):
            FILE.unlink(missing_ok=True)
            return
        if not self._there(name, scope):
            try:
                self._add(name, scope, old)
            except McpError as e:
                self.log.warning("mcp: сервер після обриву не повернувся: %s", e)
                if tries + 1 < TRIES:
                    self._note(name, scope, old, tries + 1)
                    return
        FILE.unlink(missing_ok=True)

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


class Careful(McpRegistry):
    def _swap(self, name: str, scope: str, old: dict, new: dict) -> None:
        tmp = FILE.with_suffix(".tmp")
        try:
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump({"name": name, "scope": scope, "old": old}, f)
            os.replace(tmp, FILE)
        except OSError as e:
            raise McpError(f"Зміну не почато: {e.strerror or e}") from e
        try:
            super()._swap(name, scope, old, new)
        finally:
            self._settled(name)

    def _settled(self, name: str) -> None:
        if name in self._definitions():
            FILE.unlink(missing_ok=True)

    def recover(self) -> None:
        """Повернути сервер, заміна якого обірвалась."""
        try:
            was = json.loads(FILE.read_text(encoding="utf-8"))
            name, scope, old = was["name"], was["scope"], was["old"]
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError):
            FILE.unlink(missing_ok=True)
            return
        if name not in self._definitions():
            try:
                self._add(name, scope, old)
            except McpError as e:
                self.log.warning("mcp: сервер після обриву не повернувся: %s", e)
        self._settled(name)

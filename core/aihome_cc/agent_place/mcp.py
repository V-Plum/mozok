"""Сервери MCP для Claude Code, коли агенти живуть окремим користувачем (AH-329).

Той самий McpRegistry працює на їхньому боці: там `claude`, там файли налаштувань, там і зміна — уся за одне прохання. Обірвалась
посередині — прибране визначення повертає наступне прохання (mcp_careful.py). Ядро дістає те, що й так показує сторінка: назви змінних і заголовків без значень. Тут — лише
пам'ять про останнє читання.
"""
from __future__ import annotations

from ..mcp_servers import _STATES, TRANSPORTS, McpError, McpRegistry
from . import shape as s
from .place import CutShort, Place, quoted

LIST, CHANGE, LOOK = 150.0, 330.0, 20.0
ROWS, WIDE = 300, 1000
SERVER = {"name": s.exact(WIDE), "state": s.one_of(*{x for _, x in _STATES}, "unknown"), "status": s.line(300), "transport": s.one_of(*TRANSPORTS, "ws"), "target": s.line(WIDE),
          "scope": s.maybe(s.one_of("user", "local", "project", "plugin")), "editable": s.flag, "removable": s.flag, "env": s.lines(200, 200), "headers": s.lines(200, 200),
          "command": s.line(WIDE), "args": s.lines(500, WIDE), "url": s.line(4 * WIDE), "args_hidden": s.flag, "url_hidden": s.flag}


class PlaceMcp(McpRegistry):
    own_login = False                        # сторінка входу відкрилась би на сервері, а не в людини

    def __init__(self, log, place: Place):
        super().__init__(log, cwd=place.work)
        self._place = place
        self._known: dict[str, dict] = {}    # записане в налаштуваннях, з останнього читання: {назва: рядок для сторінки}

    def exe(self) -> str | None:
        return self._place.claude()

    def _do(self, act: str, wait: float, *args) -> dict:
        try:
            got = self._place.once("mcp", wait, act=act, cwd=self.cwd, args=list(args))
        except CutShort as e:
            raise McpError("Claude Code не відповів вчасно." if act in ("list", "quick") else "Служба агентів не договорила: зміна могла відбутись. Оновіть перелік і перевірте сервер.") from e
        except OSError as e:
            raise McpError(str(e)) from e
        if not isinstance(got, dict) or not isinstance(got.get("got"), dict):
            raise McpError(quoted(got.get("refused") if isinstance(got, dict) else None))
        return got["got"]

    def _servers(self, act: str, wait: float) -> list[dict]:
        got = self._do(act, wait)
        if got.get("available") is not True or not isinstance(got.get("servers"), list):
            raise McpError("Claude Code не знайдено на цьому комп'ютері.")
        return [r for r in s.rows(got["servers"], SERVER, ROWS) if r["name"]]

    def _keep(self, rows: list[dict]) -> None:
        self._known = {r["name"]: r for r in rows if r["scope"] in ("user", "local", "project")}

    # ---- чим користується McpRegistry ----
    def _fresh(self) -> None:
        self._keep(self._servers("quick", LOOK))

    def _definitions(self) -> dict[str, tuple[str, dict]]:
        return {n: (r["scope"], {"type": r["transport"]}) for n, r in self._known.items()}

    def _rows(self) -> list[dict]:
        gen = self._gen
        rows = self._servers("list", LIST)
        with self._lock:
            if gen == self._gen:             # доки сервери відповідали, щось змінили: новіше вже прочитав _fresh
                self._keep(rows)
        return rows

    def _public(self, row: dict, defs: dict) -> dict:
        have = self._known.get(row["name"]) or row
        out = {k: have[k] for k in SERVER if k in have}
        return dict(out, state=row["state"] or "unknown", status=row["status"], can_login=False)

    def quick(self) -> dict:
        """Доки триває зміна, сторінка не чекає на неї: їй — останнє відоме."""
        if not self._lock.acquire(timeout=1.0):
            last, known = list(self._last), dict(self._known)
            had = {r["name"] for r in last}
            return self._answer(last + [dict(r, state="unknown", status="Not checked") for n, r in known.items() if n not in had], None)
        try:
            return super().quick()
        finally:
            self._lock.release()

    # ---- зміни ----
    def _change(self, act: str, name: str, *args) -> dict:
        with self._lock:
            try:
                return self._do(act, CHANGE, *args)
            finally:
                self._changed(name)

    def add(self, body: dict) -> dict:
        name = str(body.get("name") or "").strip()
        got = self._change("add", name, body)
        return {"name": name, "scope": s.line(20)(got.get("scope"))}

    def update(self, name: str, body: dict) -> dict:
        return {"name": name, "changed": self._change("update", name, name, body).get("changed") is True}

    def remove(self, name: str) -> dict:
        self._change("remove", name, name)
        return {"name": name}

    def logout(self, name: str) -> None:
        self._change("logout", name, name)

    def login(self, name: str) -> dict:
        raise McpError("Claude Code працює під окремим користувачем: увійти на сервер звідси не можна. Додайте ключ сервера заголовком.")

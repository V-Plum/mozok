"""Те, що Mozok дає коду плагіна (AH-248): реєстрація перевірок, дій, завдань, двигунів, роутерів. Опис для авторів — docs/PLUGINS.md."""
from __future__ import annotations
import pathlib

from . import paths, plugin_settings
from .extensions import Helper, ext
from .home import link

API = 1


class PluginError(Exception):
    """Причина, чому плагін не працює; показується людині."""


class Api:
    """Те, що отримує setup(api) у plugin.py."""

    version = API

    def __init__(self, host: "Plugins", rec: dict, folder: pathlib.Path):
        self._host, self._rec, self.dir, self.id = host, rec, folder, rec["id"]
        self.facade, self.log, self.ha = host.facade, host.log, link
        self.data_dir = paths.STATE / "plugins" / rec["id"]
        self.house = paths.HOUSE

    @property
    def settings(self) -> dict:
        """Налаштування плагіна: config.yaml → plugins.settings.<id>."""
        return plugin_settings.current(self.facade.config, self.id, self._rec.get("fields") or [])

    def group(self, id: str, title: str) -> None:
        from .checks import GROUPS
        GROUPS.setdefault(id, title)

    def check(self, id, title, group, prefixes, ok_text, run, summary="") -> None:
        """run(wd, memory, authoritative) → [(ключ, текст)] | None. Ключі мають починатись з одного з prefixes."""
        from .checks import Check
        reg = self.facade.checks
        if any(c.id == id for c in reg.all()):
            raise PluginError(f"перевірка «{id}» уже є")
        for p in prefixes:
            if any(p.startswith(q) or q.startswith(p) for c in reg.all() for q in c.prefixes):
                raise PluginError(f"префікс «{p}» перевірки «{id}» уже зайнятий")
        reg.register(Check(id, title, group, tuple(prefixes), ok_text, run, summary))
        self._rec["checks"] += 1

    def action(self, id, title, risk, summary, run, target="", preview=None, params=None) -> None:
        """preview(params) → рядки «що сталося б» для запиту власникові (AH-232): лише читає, нічого не виконує.
        params — які параметри приймає дія: {"назва": "boolean?"}, {} — жодних; решту ядро відхилить (AH-340)."""
        from .actions import Action
        self.facade.actions.register(Action(id, title, risk, summary, run, target=target, preview=preview, params=params))
        self._rec["actions"] += 1

    def job(self, definition: dict) -> None:
        self.facade.jobs.add_defs(self.id, [definition])
        self._rec["jobs"] += 1

    def engine(self, cls, title: str, interval_sec: int = 300, **kw) -> None:
        """Двигун: клас від api.Engine із методом tick(), що повертає телеметрію."""
        from . import state
        key = f"engines.{cls.name}.interval_sec"
        e = cls(self.facade, self.log, interval_sec=self.facade.config.get(key, interval_sec), interval_key=key, **kw)
        e.from_plugin = True
        state.ENGINE_TITLES[cls.name] = title
        self._host.engines.append(e)
        self._rec["engines"] += 1

    @property
    def Engine(self):
        from .engines.base import Engine
        return Engine

    def router(self, cls) -> None:
        """Вид роутера: клас від api.Router (docs/ROUTERS.md)."""
        from . import routers
        try:
            routers.register(cls)
        except routers.RouterError as e:
            raise PluginError(f"роутер: {e}") from None
        self._rec["routers"] = self._rec.get("routers", 0) + 1

    @property
    def Router(self):
        from .routers import Router
        return Router

    def expected(self, fn) -> None:
        """fn(вартовий) → причина, з якої нові збої зараз очікувані (наприклад, «немає світла»), або "" (AH-248)."""
        ext.expected.append(fn)

    def helper(self, name: str, engine: str, stop, pause_file) -> None:
        """Власний наглядач помічника замість вбудованого; engine — ім'я двигуна, який цей плагін реєструє (AH-248)."""
        if ext.helper is not None:
            raise PluginError("наглядача помічника вже дав інший плагін")
        ext.helper = Helper(name, engine, stop, pathlib.Path(pause_file))

    def status(self, group: str, fn) -> None:
        """fn(телеметрія) → [{id, title, state: ok|warn|crit|unknown, detail, actions}] — рядки в групі огляду."""
        self._host.status.append((self.id, group, fn))

    def english(self, texts: dict) -> None:
        from . import i18n
        for k, v in (texts or {}).items():
            i18n.EN.setdefault(str(k), str(v))

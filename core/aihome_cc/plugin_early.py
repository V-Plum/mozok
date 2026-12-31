"""Рання фаза плагіна (AH-248): `early.py` із функцією early(api) у теці плагіна.

Виконується на старті ядра до модулів, тож фасаду ще немає: лише власний вартовий, вікно тиші й запасні входи.
Довіра та сама, що й для plugin.py (відбиток або «довіряти змінам»). Працює в окремому потоці з межею часу, а
зареєстроване вступає в дію лише тоді, коли early() завершилась без помилки: збій чи зависання не зупиняє запуску
й не лишає половини налаштувань. Плагін, чия рання фаза не вдалась, далі не завантажується.
"""
from __future__ import annotations
import pathlib
import sys
import threading
from typing import Callable

import yaml

from . import paths, plugin_settings
from .extensions import Quiet, ext

FILE = "early.py"
WAIT_SEC = 20.0
_threads: dict[str, threading.Thread] = {}       # завислу ранню фазу вдруге поруч не запускаємо


class EarlyApi:
    """Те, що отримує early(api)."""

    def __init__(self, pid: str, folder: pathlib.Path, config, log):
        self.id, self.dir, self.house, self.log, self._config = pid, folder, paths.HOUSE, log, config
        self.data_dir = paths.STATE / "plugins" / pid
        self._given: dict = {"secrets": {}}

    @property
    def settings(self) -> dict:
        """Налаштування плагіна: config.yaml → plugins.settings.<id>."""
        m = yaml.safe_load((self.dir / "plugin.yaml").read_text(encoding="utf-8")) or {}
        return plugin_settings.current(self._config, self.id, plugin_settings.fields(m))

    def watchdog(self, load: Callable) -> None:
        """load() → модуль вартового з функціями, що їх має generic_watch. Викликається перед кожним проходом."""
        self._given["watch"] = load

    def quiet(self, set: Callable, left: Callable) -> None:      # noqa: A002
        """set(which, хвилини) і left(which) → секунди; which — self або ha."""
        self._given["quiet"] = Quiet(set, left)

    def home_assistant(self, url: str, token: Callable) -> None:
        """Запасний вхід: діє, коли в застосунку адреси чи токена не задано. token() → рядок або None."""
        self._given.update(ha_url=str(url), ha_token=token)

    def telegram(self, creds: Callable) -> None:
        """creds() → (токен бота, чат), коли бота не задано в застосунку."""
        self._given["telegram"] = creds

    def secret(self, name: str, fn: Callable) -> None:
        """Секрет, на який config.yaml посилається іменем (наприклад, mqtt.password_secret)."""
        self._given["secrets"][name] = fn


TAKEN = "рання фаза: це вже дав інший плагін ("


def conflict(api: EarlyApi) -> str | None:
    """Причина відмови, якщо те саме вже дав інший плагін."""
    given = api._given
    taken = [k for k in given if k != "secrets" and getattr(ext, k)] + [k for k in given["secrets"] if k in ext.secrets]
    return TAKEN + ", ".join(taken) + ")" if taken else None


def apply(api: EarlyApi) -> None:
    """Увімкнути дане плагіном."""
    given = dict(api._given)
    secrets = given.pop("secrets")
    for k, v in given.items():
        setattr(ext, k, v)
    if "watch" in given:
        ext.watch_by = api.id
    ext.secrets.update(secrets)


def hung(pid: str) -> bool:
    t = _threads.get(pid)
    return t is not None and t.is_alive()


def run(pid: str, folder: pathlib.Path, module: Callable, config, log, probe: bool = False) -> str | None:
    """Виконати early.py. module(файл, ім'я) імпортує його. None — усе гаразд, інакше причина для людини.

    probe — лише перевірити, чи тепер вона вдається: дане плагіном не вмикається."""
    api, out = EarlyApi(pid, folder, config, log), {}
    for name in [n for n in sys.modules if n.startswith(f"mozok_early_{pid}.")]:      # кожна спроба читає файли плагіна наново
        del sys.modules[name]

    def work():
        try:
            fn = getattr(module(folder / FILE, f"mozok_early_{pid}"), "early", None)
            if not callable(fn):
                out["error"] = f"у {FILE} немає функції early(api)"
                return
            fn(api)
            out["done"] = True
        except BaseException as e:               # noqa: BLE001 — чужий код, зокрема sys.exit()
            if not probe:                        # проба йде щопроходу: повний слід у журналі потрібен один раз
                log.error("плагін «%s»: рання фаза не вдалась", pid, exc_info=True)
            out["error"] = f"рання фаза: {type(e).__name__}: {e}"[:300]

    t = threading.Thread(target=work, name=f"plugin-early-{pid}", daemon=True)
    _threads[pid] = t
    t.start()
    t.join(WAIT_SEC)
    if out.get("error"):
        return out["error"]
    if not out.get("done"):
        return "рання фаза не завершилась вчасно"
    why = conflict(api)
    if not why and not probe:
        apply(api)
    return why

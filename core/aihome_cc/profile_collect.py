"""Що їде у профілі: налаштування, ключі до них, завдання, доручення, плагіни цього комп'ютера (AH-218)."""
from __future__ import annotations
import base64
import json
import pathlib
import re
import time
import yaml

from . import __version__, jobs_state, paths
from .profile_file import ProfileError

MAX_PLUGINS, MAX_FILE = 8 << 20, 32 << 20
SERVICE = "Mozok"
HOME_TOKEN, HOME_LOGIN, TELEGRAM = "home-assistant-token", "home-assistant-login", "telegram-bot-token"
# Розділи config.yaml, які переносяться. Решта — про цей комп'ютер (http, house, agents.host_port) або вирішується наново.
CONFIG = ("ha", "mqtt", "network", "voice", "backups.records", "backups.exclude", "plugins.settings", "vitals", "incidents",
          "engines.watchdog", "agents.enabled", "agents.errand_allow", "agents.provider")
ERRAND = ("id", "title", "prompt", "weekly", "daily", "cwd", "model", "effort", "budget", "created", "role", "provider")      # невідома роль лишається: таке доручення не запускається, доки її не виберуть
_PLUGIN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
BAD_FILE = "Файл {} не читається. Виправте його або приберіть, тоді зберігайте профіль."


def _keyring():
    from .seal import _keyring as kr          # те саме сховище Windows напряму
    return kr()


# ---- дрібне ----
def _read(name: str, kind: type):
    try:
        return _own(name, kind)
    except ProfileError:
        return kind()


def _own(name: str, kind: type):
    """Свій файл стану для профілю. Немає — порожньо; є, але не читається — відмова: мовчки втратити його не можна."""
    try:
        v = json.loads((paths.STATE / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return kind()
    except (OSError, ValueError):
        v = None
    if not isinstance(v, kind):
        raise ProfileError(BAD_FILE.format(name))
    return v


def _text(path: pathlib.Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, ValueError):
        raise ProfileError(BAD_FILE.format(path.name)) from None


def _dig(tree: dict, dotted: str):
    for p in dotted.split("."):
        if not isinstance(tree, dict) or p not in tree:
            return None
        tree = tree[p]
    return tree


def _put(tree: dict, dotted: str, value) -> None:
    *head, last = dotted.split(".")
    for p in head:
        tree = tree.setdefault(p, {})
    tree[last] = value


def _rows(v, kind=dict) -> list:
    return [x for x in v if isinstance(x, kind)] if isinstance(v, list) else []


def _accounts(config: dict) -> list[str]:
    """Записи сховища, що належать цим налаштуванням. Іншого з файла в сховище не потрапить."""
    routers = [str(r.get("id")) for r in _rows(_dig(config, "network.routers")) if r.get("id")]
    speech = {str(p) for side in ("stt", "tts") if (p := _dig(config, f"voice.{side}.provider"))}
    return [HOME_TOKEN, HOME_LOGIN, TELEGRAM, *("router:" + r for r in routers), *("speech:" + p for p in sorted(speech))]


# ---- експорт ----
def _plugins() -> dict:
    out, size = {}, 0
    if not paths.PLUGINS.is_dir():
        return out
    for folder in sorted(paths.PLUGINS.iterdir()):
        if not folder.is_dir() or not _PLUGIN.match(folder.name) or not (folder / "plugin.yaml").is_file():
            continue
        files = {}
        for p in sorted(folder.rglob("*")):
            if "__pycache__" in p.parts or p.is_symlink() or not p.is_file():
                continue
            size += p.stat().st_size
            if size > MAX_PLUGINS:
                raise ProfileError("Теки плагінів завеликі для профілю (понад 8 МБ). Приберіть із них дані або перенесіть вручну.")
            files[p.relative_to(folder).as_posix()] = base64.b64encode(p.read_bytes()).decode("ascii")
        out[folder.name] = files
    return out


def _words(d: dict) -> dict:
    """Число в команді ([python, x.py, 5]) ядро виконує як слово — так його й записуємо."""
    d = dict(d)
    if isinstance(d.get("command"), list):
        d["command"] = [str(x) if type(x) in (int, float) else x for x in d["command"]]
    if isinstance(d.get("native"), dict):
        d["native"] = _words(d["native"])
    return d


def _own_jobs() -> list[dict]:
    """Завдання — рядками, а не текстом YAML: у файлі профілю немає чого розгортати."""
    from .jobs import read_defs
    try:
        raw = yaml.safe_load(_text(paths.JOBS)) or {}
        rows = [_words({**d, "id": str(d["id"])}) for d in raw.get("jobs") or []]
        read_defs(rows)
        return json.loads(json.dumps(rows, ensure_ascii=False, default=str))
    except ProfileError:
        raise
    except Exception:                            # noqa: BLE001 — ядро такого файла теж не читає
        raise ProfileError(BAD_FILE.format(paths.JOBS.name)) from None


def collect(facade, keyring_fn=_keyring, now=time.time) -> dict:
    whole, conf = facade.config.all(), {}
    if facade.protect.broken or facade.protect.unsigned:      # тут агентам зараз закрито все; порожній список на новому місці відкрив би
        raise ProfileError("Список захищеного від агентів змінено не через Mozok або він не читається. Перегляньте його в налаштуваннях, тоді зберігайте профіль.")
    for key in CONFIG:
        v = _dig(whole, key)
        if v not in (None, {}, []):
            _put(conf, key, v)
    if "ha" in conf:
        conf["ha"].pop("vm", None)               # віртуальна машина на цьому комп'ютері
    secrets = {}
    try:
        kr = keyring_fn()
        for account in _accounts(conf):
            if v := kr.get_password(SERVICE, account):
                secrets[account] = v
    except Exception as e:                       # noqa: BLE001 — профіль без ключів виглядав би повним, а не був би таким
        raise ProfileError("Сховище паролів не відповідає: профіль без ключів не роблю. Спробуйте ще раз.") from e
    from .profile_roles import carried
    errands = [{k: e[k] for k in ERRAND if k in e} for e in _rows(_own("errands.json", list))]
    jobs_state, guarded = _own("jobs.json", dict), _own("ha_protected.json", dict)
    return {
        "v": 1, "app": __version__, "made": round(now()), "config": conf, "secrets": secrets, "secrets_file": _text(paths.SECRETS),
        "jobs": _own_jobs(), "job_modes": sorted(k for k, v in jobs_state.items() if isinstance(v, dict) and v.get("mode") == "native"),
        "errands": errands, "roles": carried(errands, getattr(facade, "roles", None)),
        "rules": [r for r in facade.gateway.rules.list() if "until" not in r],
        "protected": {k: _rows(guarded.get(k), str) for k in ("patterns", "legacy")},
        "checks": _rows(_own("checks.json", dict).get("paused"), str),
        "telegram": _own("telegram.json", dict), "radio": _own("radio.json", dict), "plugins": _plugins(),
    }

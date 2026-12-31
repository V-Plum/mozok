"""Завантаження/збереження config.yaml — canonical source of truth.

Керування (з HA/GUI) йде ЧЕРЕЗ фасад, який викликає Config.set() → валідація →
persist сюди. Ніхто, крім ядра, не редагує файл під час роботи.
"""
from __future__ import annotations
import copy
import pathlib
import threading
import yaml

# Дефолти = документація структури. Реальні значення — з config.yaml (глибокий merge).
DEFAULTS = {
    "core": {"log_level": "INFO", "alive_tick_sec": 5},
    "engines": {
        "watchdog": {"enabled": True, "interval_sec": 900, "notify": True},
        "collector": {"enabled": False},
    },
    "ha": {},                 # url, kind, name — пише home.Link; токена тут немає ніколи
    "house": {"root": None},  # тека з власними скриптами й моделлю дому
    "plugins": {"trusted": [], "settings": {}},
    "voice": {},              # голосові звернення (AH-196); ключі сервісів мови — у сховищі Windows
    "network": {"routers": [], "protected": []},      # паролів тут немає: вони в сховищі Windows
    "backups": {"targets": [], "records": [], "exclude": []},
    "mqtt": {
        "enabled": False, "host": "homeassistant", "port": 1883,
        "user": "aihome_cc", "password_secret": "mqtt_cc",
        "base_topic": "aihome/cc", "discovery_prefix": "homeassistant",
        "heartbeat_sec": 30, "expire_after": 90, "device_name": "Mozok",
    },
    "http": {"enabled": True, "host": "127.0.0.1", "port": 8787},
    "mcp": {"enabled": False},
    "autostart": {"mode": "interactive_task"},
}


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, path: pathlib.Path):
        self.path = pathlib.Path(path)
        self._lock = threading.RLock()
        self._data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self):
        with self._lock:
            if self.path.exists():
                loaded = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
                self._data = _deep_merge(DEFAULTS, loaded)
            else:
                self._data = copy.deepcopy(DEFAULTS)

    def get(self, dotted: str, default=None):
        """config.get('mqtt.host')."""
        with self._lock:
            node = self._data
            for part in dotted.split("."):
                if not isinstance(node, dict) or part not in node:
                    return default
                node = node[part]
            return copy.deepcopy(node)

    def all(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def set(self, dotted: str, value) -> None:
        """Точкова зміна + persist. Валідацію робить фасад ПЕРЕД викликом."""
        with self._lock:
            before = copy.deepcopy(self._data)
            node = self._data
            parts = dotted.split(".")
            for part in parts[:-1]:
                if node.get(part) is None:       # і «settings:» без значення в config.yaml
                    node[part] = {}
                node = node[part]
            node[parts[-1]] = value
            try:
                self._save_locked()
            except Exception:            # на диск не лягло — і в пам'яті не міняємо, інакше його допише наступна зміна
                self._data = before
                raise

    def _save_locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".yaml.tmp")
        tmp.write_text(
            yaml.safe_dump(self._data, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        tmp.replace(self.path)

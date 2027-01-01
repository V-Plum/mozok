"""Плагіни (AH-159): перевірки, дії, завдання, двигуни й рядки стану, що належать конкретному дому.

Плагін — тека DATA\\plugins\\<id> з plugin.yaml (опис; перевірки, дії й завдання без коду) і, за потреби,
plugin.py з функцією setup(api) та early.py з функцією early(api) — ранньою фазою (plugin_early.py). Документація — docs/PLUGINS.md.

Довіра: код плагіна працює в процесі ядра з усіма його правами. Тому знайдений плагін вимкнений, доки
людина не ввімкне його в застосунку; разом із увімкненням запам'ятовується відбиток файлів. Змінились
файли — плагін не завантажиться до нового підтвердження. Власний плагін, який людина править сама, можна
позначити «довіряти змінам»: тоді відбиток не звіряється.

Де це лежить (AH-269): і ввімкнення, і довіра — у теці стану (`state/plugins.json`), куди вартовий файлів не пускає
агентів, і з печаткою (seal.py). Раніше довірені плагіни перелічувались у config.yaml → plugins.trusted, який агент
може правити: рядок там означав «виконай цю теку з правами Mozok». Тепер той перелік один раз переноситься у файл
стану, з config.yaml прибирається й більше не читається. Файл стану, змінений не через Mozok, не діє зовсім:
жоден плагін не завантажиться, доки людина не ввімкне потрібні заново.
Зміни діють після перезапуску ядра.
"""
from __future__ import annotations
import hashlib
import importlib.util
import json
import pathlib
import re
import sys
import threading
import time

import yaml

from . import paths, plugin_early, plugin_settings, plugin_shelf
from . import seal as sl
from .extensions import ext
from .file_seal import FileSeal
from .plugin_api import API, Api, PluginError
from .plugin_yaml import Described

SEAL = "plugins"
UNSIGNED = "Перелік увімкнених плагінів змінено не через Mozok: жоден плагін не завантажено. Увімкніть потрібні заново в налаштуваннях"
STRAY = ("Це з'ясувалось уже після старту, бо сховище паролів мовчало: плагіни з цього переліку ще працюють. "
         "Перезапустіть Mozok, тоді ввімкніть потрібні заново в налаштуваннях.")
STRAY_NOTE = ("Перелік увімкнених плагінів змінено не через Mozok, і з'ясувалось це вже після старту: плагіни з нього ще працюють. "
              "Перезапустіть Mozok, тоді ввімкніть потрібні заново в налаштуваннях")
SEALED = "Перелік увімкнених плагінів запечатано: зміни не через Mozok тепер буде видно"
RETRY = (0, 2, 5)                              # паузи перед спробами ранньої фази, с
EARLY_SEC = 45                                 # довше за це на повторні спроби старт ядра не чекає
CORE_ENGINES = ("watchdog", "collector")       # двигуни ядра, які вмикає config.yaml; решту дають плагіни
_ID = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


class PluginBusy(PluginError):
    """Файл плагіна є, але саме зараз не читається."""


def fingerprint(folder: pathlib.Path) -> str:
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(p.relative_to(folder).as_posix().encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def _english(m: dict) -> dict:
    en = m.get("en")
    return {str(k): str(v) for k, v in en.items()} if isinstance(en, dict) else {}


class Plugins(Described):
    def __init__(self, facade, log, root: pathlib.Path | None = None, state_file: pathlib.Path | None = None, seal=None):
        self.facade, self.log = facade, log
        self.root = root or paths.PLUGINS
        self.file = state_file or paths.STATE / "plugins.json"
        self.seal = seal                           # seal.Seal або None (тести без печатки)
        self._fs = FileSeal(seal, SEAL)
        self.unsigned = False                      # файл стану змінено чи стерто не через Mozok: нічого не вмикаємо
        self.unreadable = False                    # файл є, але не читається (тоді перед першим записом лишаємо його копію)
        self.unsealed = False                      # печатка є, але файл зараз без неї (сховище паролів недоступне)
        self.ignored: list[str] = []               # записи plugins.trusted у config.yaml, які вже не діють
        self._lock = threading.RLock()
        self.engines: list = []
        self.status: list[tuple] = []
        self.loaded: dict[str, dict] = {}
        self._on: dict[str, str] = {}
        self._trust: set[str] = set()
        self._notes: list[tuple] = []              # рядки журналу, поки його ще немає (рання фаза)
        self._loose = False                        # поки сховище паролів мовчало, файл переписали без печатки
        self._read()
        self._blind = self.unsigned                # цей запуск ядра плагінів не завантажив
        self._stray = False                        # а цей — завантажив, і лише потім з'ясувалось, що перелік змінено не через Mozok (AH-332)

    @staticmethod
    def _payload(on: dict, trust) -> bytes:
        return json.dumps({"on": on, "trusted": sorted(trust)}, ensure_ascii=False, sort_keys=True).encode("utf-8")

    def _read(self) -> None:
        """Прочитати файл стану (новий вигляд або давній плаский), звірити печатку, один раз перенести plugins.trusted."""
        moved, raw, exists = False, None, True
        try:
            raw = json.loads(self.file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            exists = False
        except (OSError, ValueError):
            raw = None
        if exists and not isinstance(raw, dict):   # файл є, але не читається: нічого не вмикаємо й нічого поверх не пишемо
            self.unsigned = self.unreadable = True
            self.log.error("плагіни: файл стану не читається — жоден плагін не вмикається, доки людина не ввімкне їх заново")
            self._say("plugin.unsigned", False, "Перелік увімкнених плагінів не читається: жоден плагін не завантажено. "
                      "Увімкніть потрібні заново в налаштуваннях; старий файл лишиться поруч копією")
            return
        on, trust = {}, set()
        if exists and raw.get("_v") == 2:
            moved = True
            if isinstance(raw.get("on"), dict):
                on = {str(k): str(v) for k, v in raw["on"].items() if _ID.match(str(k))}
            if isinstance(raw.get("trusted"), list):
                trust = {str(x) for x in raw["trusted"] if isinstance(x, str) and _ID.match(x)}
        elif exists:                               # давній вигляд: {id: відбиток}
            on = {str(k): str(v) for k, v in raw.items() if _ID.match(str(k))}
        st = None
        if self.seal is not None:
            if not exists:
                st = self._fs.state(b"?", None)
            elif moved:
                listed = raw.get("trusted")
                whole = isinstance(raw.get("on"), dict) and isinstance(listed, list) and all(isinstance(x, str) for x in listed)
                st = self._fs.state(self._payload(raw["on"], listed) if whole else b"?", raw.get("seal"))
            else:
                st = self._fs.state(b"?", None)              # давній файл: або ще не запечатували, або підклали замість запечатаного
            if st == sl.BAD:
                self.unsigned = True
                self.log.error("плагіни: файл стану змінено чи стерто не через Mozok — жоден плагін не вмикається, доки людина не ввімкне їх заново")
                self._say("plugin.unsigned", False, UNSIGNED)
                return
            self.unsealed = True                   # до першого вдалого запису з печаткою
        self._on, self._trust = on, trust
        try:
            listed = self.facade.config.get("plugins.trusted", []) or []
        except Exception:                                    # noqa: BLE001
            listed = []
        listed = [str(x) for x in listed if isinstance(x, str) and _ID.match(x)] if isinstance(listed, list) else []
        if not moved:                              # перше читання новою версією: переносимо перелік із config.yaml
            self._trust |= set(listed)
            try:
                self._write()
                if listed:
                    self._say("plugin.trust", True, "Довіру до плагінів перенесено з config.yaml у теку стану: " + ", ".join(sorted(listed)))
            except OSError as e:
                self.log.error("плагіни: перелік довірених не перенесено на диск (%r); до перезапуску він діє", e)
                return
        else:
            if st == sl.OK:
                self.unsealed = False
            elif st == sl.NEW:                     # файл нового вигляду без печатки (сховище паролів тоді не працювало): запечатуємо зараз
                try:
                    self._write()
                    if not self.unsealed:
                        self._say("plugin.seal", True, SEALED)
                except OSError as e:
                    self.log.error("плагіни: файл стану не запечатано (%r)", e)
            extra = sorted(set(listed) - self._trust)
            if extra:                              # рядок, доданий у config.yaml уже після перенесення, не діє
                self.ignored = extra
                self.log.warning("плагіни: plugins.trusted у config.yaml більше не діє (%s) — довіру вмикають у вікні Mozok", ", ".join(extra))
                self._say("plugin.trust", False, "Рядок plugins.trusted у config.yaml більше не діє, його прибрано: " + ", ".join(extra)
                          + ". Довіру до плагіна вмикають у налаштуваннях Mozok")
        if listed:                                 # перенесене чи недійсне прибираємо, щоб рядок у config.yaml не вводив в оману
            try:
                self.facade.config.set("plugins.trusted", [])
            except Exception as e:                           # noqa: BLE001
                self.log.info("плагіни: plugins.trusted не прибрано з config.yaml: %r", e)

    def _verify(self, force: bool = False) -> None:
        """Сховище мовчало на старті (AH-332): щойно воно відповість, звірити прочитане. Під замком. Уже завантажений код назад
        не забрати, але й далі він не вмикається: перелік порожній, доки людина не ввімкне потрібне заново й не перезапустить ядро."""
        st = self._fs.again(force)
        if st is None:
            return
        if st == sl.BAD:
            self._stray = bool(self.loaded)
            self.unsigned, self._blind = True, not self._stray
            self._on, self._trust = {}, set()
            self.log.error("плагіни: сховище паролів відповіло — файл стану змінено чи стерто не через Mozok")
            self._say("plugin.unsigned", False, STRAY_NOTE if self._stray else UNSIGNED)
            return
        if st == sl.OK and not self._loose:
            self.unsealed = False
            return
        try:
            self._write()
            if st == sl.NEW and not self.unsealed:
                self._say("plugin.seal", True, SEALED)
        except OSError as e:
            self._fs.owe()
            self.log.error("плагіни: файл стану не запечатано (%r)", e)

    def _say(self, action: str, ok: bool, text: str) -> None:
        journal = getattr(self.facade, "journal", None)
        if journal is None:
            self._notes.append((action, ok, text))
        else:
            try:
                journal.add("ядро", action, ok, text)
            except Exception:                                # noqa: BLE001
                self.log.exception("плагіни: рядок журналу не записано")

    def _write(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        data = {"_v": 2, "on": dict(self._on), "trusted": sorted(self._trust)}
        mac = self._fs.stamp(self._payload(data["on"], data["trusted"]))
        if mac:
            data["seal"] = mac
        if self.unreadable:                        # нечитаний файл не стираємо: з нього, можливо, ще щось видно
            try:
                self.file.replace(self.file.with_name(f"{self.file.stem}.broken-{time.strftime('%Y%m%d-%H%M%S')}.json"))
            except OSError:
                pass
            self.unreadable = False
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.file)
        self.unsealed = self._loose = self.seal is not None and not mac

    def _manifest(self, folder: pathlib.Path) -> dict:
        try:
            m = yaml.safe_load((folder / "plugin.yaml").read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise PluginError("немає plugin.yaml") from None
        except OSError:
            raise PluginBusy("plugin.yaml зараз не читається: файл зайнятий") from None
        except yaml.YAMLError as e:
            raise PluginError("plugin.yaml не читається: " + str(e).splitlines()[0]) from None
        if not isinstance(m, dict) or not m.get("name"):
            raise PluginError("у plugin.yaml має бути name")
        if m.get("id", folder.name) != folder.name or not _ID.match(folder.name):
            raise PluginError("id плагіна має збігатися з назвою теки: малі латинські літери, цифри, підкреслення")
        if int(m.get("api", 1)) > API:
            raise PluginError("плагін потребує новішої версії Mozok")
        return m

    def _scan(self) -> list[pathlib.Path]:
        try:
            return sorted(p for p in self.root.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
        except OSError:
            return []

    def _trusted(self, pid: str) -> bool:
        return pid in self._trust

    def _admit(self, folder: pathlib.Path) -> None:
        """Чи можна виконувати код цієї теки: та сама перевірка для ранньої фази й основної."""
        pid = folder.name
        if not self._trusted(pid) and self._on[pid] != fingerprint(folder):
            raise PluginError("файли змінились після ввімкнення — перегляньте й підтвердьте ще раз")

    @staticmethod
    def _module(code: pathlib.Path, name: str):
        spec = importlib.util.spec_from_file_location(name, code, submodule_search_locations=[str(code.parent)])
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod

    def _rec(self, pid: str) -> dict:
        return self.loaded.setdefault(pid, {"id": pid, "checks": 0, "actions": 0, "jobs": 0, "engines": 0, "error": None})

    def load_early(self) -> None:
        """Рання фаза (AH-248): до модулів ядра, лише для плагінів із early.py. Помилка — плагін далі не завантажується."""
        ext.clear()
        with self._lock:
            self._verify(True)
        limit = time.time() + EARLY_SEC
        for folder in self._scan():
            pid = folder.name
            if (pid not in self._on and not self._trusted(pid)) or not (folder / plugin_early.FILE).is_file():
                continue
            rec = self._rec(pid)
            for pause in RETRY:              # на старті комп'ютера файл буває ще зайнятий
                if pause and time.time() + pause > limit:
                    break
                time.sleep(pause)
                again = True                 # збій минущий: пробуємо ще, а далі — recovered()
                try:
                    m = self._manifest(folder)
                    self._admit(folder)
                    fs = self._fields(m)
                    rec["applied"] = plugin_settings.values(fs, self.facade.config.get(f"plugins.settings.{pid}"))
                    rec["error"] = plugin_early.run(pid, folder, self._module, self.facade.config, self.log)
                    again = not str(rec["error"]).startswith(plugin_early.TAKEN)
                except PluginError as e:     # не минуще: файли змінились або опис зламано — вирішує людина
                    rec["error"], again = str(e), isinstance(e, PluginBusy)
                except Exception as e:       # noqa: BLE001 — старт ядра від чужого коду не залежить
                    rec["error"] = f"{type(e).__name__}: {e}"[:300]
                if not rec["error"] or not again or plugin_early.hung(pid):
                    break
            rec["early"] = "failed" if rec["error"] and again else None
            if rec["error"]:
                self.log.error("плагін «%s»: %s", pid, rec["error"])

    def recovered(self) -> bool:
        """Чи пройшла б тепер рання фаза, що не вдалась на старті: тоді досить перезапустити ядро."""
        bad = [pid for pid in self.failed() if self.loaded[pid].get("early") == "failed"]
        for pid in bad:
            if plugin_early.hung(pid):
                continue
            try:
                self._manifest(self.root / pid)
                self._admit(self.root / pid)
                if not plugin_early.run(pid, self.root / pid, self._module, self.facade.config, self.log, probe=True):
                    return True
            except Exception as e:           # noqa: BLE001 — вимкнено, змінено чи стерто: вирішує людина
                self.log.info("плагін «%s»: перезапускати ядро ще зарано (%s)", pid, type(e).__name__)
        return False

    def load_all(self) -> None:
        notes, self._notes = self._notes, []
        for n in notes:
            self._say(*n)
        with self._lock:
            self._verify(True)
        for folder in self._scan():
            pid = folder.name
            if pid not in self._on and not self._trusted(pid):
                continue
            rec = self._rec(pid)
            if rec["error"]:                 # рання фаза не вдалась: без неї перевірки цього плагіна спираються ні на що
                continue
            try:
                self._admit(folder)
                self._load(folder, rec)
                self.log.info("плагін «%s»: перевірок %d, дій %d, завдань %d, двигунів %d", pid, rec["checks"], rec["actions"], rec["jobs"], rec["engines"])
            except PluginError as e:
                rec["error"] = str(e)
            except Exception as e:           # noqa: BLE001 — чужий код: помилка одного не зупиняє ядро
                self.log.exception("плагін «%s» не завантажився", pid)
                rec["error"] = f"{type(e).__name__}: {e}"[:300]
            if rec["error"]:
                self.log.warning("плагін «%s»: %s", pid, rec["error"])

    def _load(self, folder: pathlib.Path, rec: dict) -> None:
        m, api = self._manifest(folder), Api(self, rec, folder)
        try:
            rec["fields"] = plugin_settings.fields(m)
            rec["applied"] = vals = plugin_settings.values(rec["fields"], api.settings)
            plugin_settings.need(rec["fields"], vals)
            checks = [{**plugin_settings.fill({**c, "message_en": _english(m).get(str(c.get("message")))}, vals), "id": c.get("id")}
                      for c in m.get("checks") or []]
        except plugin_settings.SettingsError as e:
            raise PluginError(str(e)) from None
        api.english(_english(m))
        for g in m.get("groups") or []:
            api.group(str(g["id"]), str(g["title"]))
        for c in checks:
            self._yaml_check(api, c)
        for a in m.get("actions") or []:
            self._yaml_action(api, a)
        for j in m.get("jobs") or []:
            api.job(json.loads(json.dumps(j, default=str).replace("{plugin}", json.dumps(str(folder))[1:-1])))
        code = folder / "plugin.py"
        if code.is_file():
            mod = self._module(code, f"mozok_plugin_{folder.name}")
            if not callable(getattr(mod, "setup", None)):
                raise PluginError("у plugin.py немає функції setup(api)")
            mod.setup(api)

    # ---- рядки огляду ----
    def items(self, telemetry: dict) -> dict[str, list]:
        out: dict[str, list] = {}
        for pid, group, fn in self.status:
            try:
                rows = [{"id": r["id"], "title": r["title"], "state": r.get("state", "unknown"), "detail": r.get("detail", ""),
                         "actions": list(r.get("actions", ())), "check": None, "paused": False} for r in fn(telemetry) or []]
            except Exception as e:           # noqa: BLE001
                rows = [{"id": f"plugin:{pid}:status", "title": f"Плагін «{pid}» не віддав стан", "state": "unknown",
                         "detail": repr(e)[:200], "actions": [], "check": None, "paused": False}]
            out.setdefault(group, []).extend(rows)
        return out

    def failed(self) -> list[str]:
        return [pid for pid, r in self.loaded.items() if r["error"]]

    def _base(self, pid: str) -> bool:
        """Плагін із ранньою фазою — той, на якому тримається дім: без нього немає ні його вартового, ні входів."""
        return (self.root / pid / plugin_early.FILE).is_file()

    def missing_engines(self) -> list[str]:
        """Увімкнені в config.yaml двигуни, яких ніхто не дав: плагін застарів, вимкнений або не завантажився."""
        conf, have = self.facade.config.get("engines", {}) or {}, getattr(self.facade, "_engine_objs", {})
        return [n for n, c in conf.items() if n not in CORE_ENGINES and n not in have and isinstance(c, dict) and c.get("enabled")]

    def broken(self) -> dict[str, str]:
        """Збої, про які має сказати вартовий: {ключ: текст}. Решта видна лише на огляді."""
        with self._lock:
            self._verify()
        out = {f"plugin:{pid}": f"Плагін «{pid}» не працює: {self.loaded[pid]['error']}" for pid in self.failed() if self._base(pid)}
        if self._blind and any(self._base(p.name) for p in self._scan()):      # і після «почати заново»: завантажить їх лише перезапуск
            out["plugin:unsigned"] = "Плагіни не завантажено: перелік увімкнених змінено не через Mozok або він не читається. Увімкніть потрібні заново в налаштуваннях"
        if self._stray:
            out["plugin:unsigned"] = STRAY_NOTE
        if not out:
            out = {f"plugin:engine:{n}": f"Двигун «{n}» увімкнено в config.yaml, але жоден плагін його не дав" for n in self.missing_engines()}
        return out

    def healed(self, key: str) -> bool:
        """Чи справді минув збій із broken(): інша причина або вимкнений плагін — ще не «відновлено»."""
        kind = key.removeprefix("plugin:")
        if kind == "unsigned":
            return not (self._blind or self._stray)
        if kind.startswith("engine:"):
            return kind.removeprefix("engine:") in getattr(self.facade, "_engine_objs", {})
        return kind in self.loaded and not self.loaded[kind]["error"]

    def problems(self) -> list[dict]:
        def row(key, title, detail, state="warn"):
            return {"id": key, "title": title, "state": state, "detail": detail, "actions": [], "check": None, "paused": False}
        out = [row(f"plugin:{pid}", f"Плагін «{pid}» не працює", self.loaded[pid]["error"], "crit" if self._base(pid) else "warn") for pid in self.failed()]
        out += [row(k, text, "Плагін вимкнено, він застарів або не завантажився. Непотрібний двигун вимкніть у config.yaml.", "crit")
                for k, text in self.broken().items() if k.startswith("plugin:engine:")]
        if self._blind and not self.unsigned:      # людина вже підтвердила перелік, та плагіни завантажує лише перезапуск
            out.append(row("plugin:unsigned", "Плагіни ще не завантажено", "Перезапустіть Mozok, щоб увімкнені плагіни запрацювали.", "crit"))
        if self._stray:
            out.append(row("plugin:unsigned", "Перелік увімкнених плагінів змінено не через Mozok", STRAY, "crit"))
        elif self.unsigned:
            out.append(row("plugin:unsigned", "Перелік увімкнених плагінів не читається" if self.unreadable else "Перелік увімкнених плагінів змінено не через Mozok",
                           "Жоден плагін не завантажено. Увімкніть потрібні заново в налаштуваннях."))
        if self.ignored:
            out.append(row("plugin:config-trusted", "plugins.trusted у config.yaml більше не діє", "Не завантажено за цим рядком: " + ", ".join(self.ignored)
                           + ". Довіру до плагіна вмикають у налаштуваннях Mozok."))
        return out

    # ---- для інтерфейсу ----
    def describe(self) -> dict:
        with self._lock:
            self._verify()
        rows = []
        for folder in self._scan():
            pid, live, vals = folder.name, self.loaded.get(folder.name), None
            row = {"id": pid, "name": pid, "version": "", "summary": "", "author": "", "has_code": (folder / "plugin.py").is_file(),
                   "trusted": self._trusted(pid), "enabled": pid in self._on or self._trusted(pid), "error": None}
            try:
                m = self._manifest(folder)
                row.update(name=str(m["name"]), version=str(m.get("version") or ""), summary=str(m.get("summary") or ""), author=str(m.get("author") or ""))
                fs = plugin_settings.fields(m)
                vals = plugin_settings.values(fs, self.facade.config.get(f"plugins.settings.{pid}"))
                row.update(settings=[{**f, "value": vals[f["key"]]} for f in fs], missing=plugin_settings.missing(fs, vals),
                           unfit=plugin_settings.unfit(fs, self.facade.config.get(f"plugins.settings.{pid}")), en=_english(m))
                row["changed"] = pid in self._on and not self._trusted(pid) and self._on[pid] != fingerprint(folder)
            except (PluginError, OSError, ValueError) as e:
                row.update(error=str(e), changed=False)
            except Exception as e:               # noqa: BLE001 — чужий опис не має ховати решту плагінів
                row.update(error=f"{type(e).__name__}: {e}"[:300], changed=False)
            if live:
                row.update({k: live[k] for k in ("checks", "actions", "jobs", "engines")}, error=live["error"] or row["error"])
                row["reload"] = row["enabled"] and not row["changed"] and vals is not None and live.get("applied", vals) != vals      # форму змінено
            row["restart"] = row.pop("reload", False) or row["enabled"] != bool(live) or bool(live and live["error"] and not row["changed"] and self._confirmed_since(pid))
            rows.append(row)
        return {"folder": str(self.root), "api": API, "plugins": rows, "offers": plugin_shelf.offers(self.root), "unsigned": self.unsigned, "stray": self._stray, "unreadable": self.unreadable,
                "ignored": list(self.ignored), "sealed": self.seal is not None and not self.unsigned and not self.unsealed}

    def reset(self, by: str) -> dict:
        """Власник побачив «змінено не через Mozok» і починає перелік заново: нічого не ввімкнено, файл знову з печаткою."""
        with self._lock:
            self._verify(True)
            if not self.unsigned:
                return self.describe()
            was = dict(self._on), set(self._trust)
            self._on, self._trust = {}, set()
            self._store(was)
        if self.facade.journal is not None:
            self.facade.journal.add(by, "plugin.set", True, "Перелік увімкнених плагінів почато заново: жоден не ввімкнено")
        return self.describe()

    def _confirmed_since(self, pid: str) -> bool:
        return pid in getattr(self, "_fresh", set())

    def set_enabled(self, pid: str, on: bool, by: str) -> dict:
        folder = self.root / pid
        if not _ID.match(pid) or not folder.is_dir():
            raise PluginError("Такого плагіна немає.")
        m = self._manifest(folder)
        if on:
            fs = self._fields(m)
            try:
                plugin_settings.need(fs, plugin_settings.values(fs, self.facade.config.get(f"plugins.settings.{pid}")))
            except plugin_settings.SettingsError as e:
                raise PluginError(str(e)) from None
        with self._lock:
            self._verify(True)
            was = dict(self._on), set(self._trust)
            if on:
                self._on[pid] = fingerprint(folder)
                self._fresh = getattr(self, "_fresh", set()) | {pid}
            else:
                self._on.pop(pid, None)
                self._trust.discard(pid)           # вимкнений плагін довіри не зберігає: наступне ввімкнення — знову з попередженням
            self._store(was)
        if self.facade.journal is not None:
            self.facade.journal.add(by, "plugin.set", True, f"Плагін «{m['name']}» " + ("увімкнено" if on else "вимкнено"))
        return self.describe()

    @staticmethod
    def _fields(m: dict) -> list[dict]:
        try:
            return plugin_settings.fields(m)
        except plugin_settings.SettingsError as e:
            raise PluginError(str(e)) from None

    def set_settings(self, pid: str, given: dict, by: str) -> dict:
        """Форма налаштувань плагіна (AH-189): перевірити й записати в config.yaml; діє після перезапуску ядра."""
        folder = self.root / pid
        if not _ID.match(pid) or not folder.is_dir():
            raise PluginError("Такого плагіна немає.")
        m = self._manifest(folder)
        fs = self._fields(m)
        with self._lock:
            try:
                changed = plugin_settings.save(self.facade.config, pid, fs, given)
            except plugin_settings.SettingsError as e:
                raise PluginError(str(e)) from None
            except OSError as e:
                raise PluginError(f"Не записано на диск: {e}") from None
        if changed and self.facade.journal is not None:
            self.facade.journal.add(by, "plugin.settings", True, f"Плагін «{m['name']}»: змінено налаштування — " + ", ".join(changed))
        return self.describe()

    def add(self, pid: str, by: str) -> dict:
        """Додати плагін із каталогу Mozok: лише файли, вмикає його людина окремо."""
        with self._lock:
            self._verify(True)
            if (pid in self._on or pid in self._trust) and not (self.root / pid).exists():
                was = dict(self._on), set(self._trust)       # дозвіл колишнього плагіна з тією самою назвою нового не вмикає
                self._on.pop(pid, None)
                self._trust.discard(pid)
                self._store(was)
            try:
                name = plugin_shelf.add(pid, self.root)
            except ValueError as e:
                raise PluginError(str(e)) from None
        if self.facade.journal is not None:
            self.facade.journal.add(by, "plugin.add", True, f"Плагін «{name}» додано з каталогу")
        return self.describe()

    def _store(self, was: tuple) -> None:
        """Записати стан; не вдалося — повернути попередній у пам'яті. Запис людини заодно знімає «змінено не через Mozok»."""
        try:
            self._write()
        except OSError as e:
            self._on, self._trust = was
            if self.seal is not None and not self.unsigned:      # сховище могло вже взяти новий відбиток, а файл лишився старим
                try:
                    self._fs.stamp(self._payload(self._on, self._trust))
                except OSError:
                    pass
            raise PluginError(f"Не записано на диск: {e}") from None
        self.unsigned = False

    def set_trusted(self, pid: str, on: bool, by: str) -> dict:
        """«Довіряти змінам»: файли плагіна більше не звіряються з відбитком. Лише для вже ввімкненого плагіна."""
        folder = self.root / pid
        if not _ID.match(pid) or not folder.is_dir():
            raise PluginError("Такого плагіна немає.")
        m = self._manifest(folder)
        with self._lock:
            self._verify(True)
            if pid not in self._on and pid not in self._trust:       # і для «зняти довіру»: інакше це ввімкнуло б плагін без попередження
                raise PluginError("Спершу ввімкніть плагін.")
            was = dict(self._on), set(self._trust)
            if on:
                self._trust.add(pid)
            else:
                self._trust.discard(pid)
                self._on[pid] = fingerprint(folder)          # далі звіряємо з тим, що є зараз
            self._store(was)
        if self.facade.journal is not None:
            self.facade.journal.add(by, "plugin.trust", True, f"Плагін «{m['name']}»: " + ("змінам файлів довіряємо без перепитування" if on else "зміни файлів знову треба підтверджувати"))
        return self.describe()

"""Перенесення Mozok на інший комп'ютер одним файлом (AH-218).

Файл профілю зашифровано цілком: AES-256-GCM, ключ — з пароля через scrypt. Пароль ніде не зберігається; без нього з
файла не видно нічого, крім того, що це профіль Mozok. Зміненого файла не розшифрувати: GCM звіряє вміст.

Що їде: під'єднання до Home Assistant, роутери, сповіщення, голос, записи копій, завдання, доручення, список
захищеного, сталі дозволи агентів, вимкнені перевірки, теки плагінів — і секрети до них зі сховища Windows.
Що ні: журнал та історія, розмови, під'єднані пристрої й доступ із мережі, помічник у Telegram (двоє з одним ботом
заважають одне одному), тека дому, порти.

Профіль — це чужий файл, доки власник не сказав інакше: у ньому є команди й код. Тому:
  * імпорт — лише туди, де ще нічого не налаштовано, і лише з вікна застосунку, після переліку вмісту;
  * завдання, копії й доручення стають на паузу: на старому комп'ютері вони можуть ще працювати, і дві копії в одну
    теку зіпсували б одна одну. Плагіни лежать вимкненими, як будь-який новий плагін;
  * беруться лише відомі розділи налаштувань. Адреси, порти, тека дому й сторінки вікна з файла не беруться ніколи.

Імпорт має два кроки. З вікна: секрети — у сховище Windows, решта — у state/profile_import.json із печаткою (seal.py).
Під час наступного старту, ще до двигунів, ядро розкладає її по файлах: живі модулі тримають свій стан у пам'яті й
переписали б його поверх.
"""
from __future__ import annotations
import base64
import hashlib
import json
import os
import pathlib
import re
import time

import yaml

from . import __version__, paths

MAGIC = b"MOZOK-PROFILE-1\n"                 # він же каже, як саме виведено ключ: параметри з файла не беруться
SALT, NONCE = 16, 12
MIN_PASSWORD = 10
MAX_PLUGINS, MAX_FILE = 8 << 20, 32 << 20
STAGED, SEAL = paths.STATE / "profile_import.json", "profile_import"
SERVICE = "Mozok"
HOME_TOKEN, HOME_LOGIN, TELEGRAM = "home-assistant-token", "home-assistant-login", "telegram-bot-token"

# Розділи config.yaml, які переносяться. Решта — про цей комп'ютер (http, house, agents.host_port) або вирішується наново.
CONFIG = ("ha", "mqtt", "network", "voice", "backups.records", "backups.exclude", "plugins.settings", "vitals", "incidents",
          "engines.watchdog", "agents.enabled")
ERRAND = ("id", "title", "prompt", "weekly", "daily", "cwd", "model", "effort", "budget", "created")
_PLUGIN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_PART = re.compile(r'^[^<>:"/\\|?*\x00-\x1f]{1,120}$')
_DEVICE = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.I)

WRONG = "Пароль не підходить або файл пошкоджено."
NOT_OURS = "Це не файл профілю Mozok."
NEWER = "Цей профіль зробила новіша версія Mozok. Спершу оновіть Mozok тут."
BUSY = "Тут Mozok уже налаштовано. Профіль переноситься лише на нове встановлення, щоб нічого не затерти."


class ProfileError(Exception):
    """Текст для людини."""


def _keyring():
    from .seal import _keyring as kr          # те саме сховище Windows напряму
    return kr()


# ---- файл ----
def _key(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=1 << 17, r=8, p=1, maxmem=256 << 20, dklen=32)


def lock(data: dict, password: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise ProfileError("Пароль закороткий: щонайменше 10 символів. У файлі — ключі від вашого дому.")
    salt, nonce = os.urandom(SALT), os.urandom(NONCE)
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    return MAGIC + salt + nonce + AESGCM(_key(password, salt)).encrypt(nonce, body, MAGIC)


def unlock(blob: bytes, password: str) -> dict:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith(MAGIC):
        raise ProfileError(NEWER if blob.startswith(b"MOZOK-PROFILE-") else NOT_OURS)
    head = len(MAGIC)
    salt, nonce, body = blob[head:head + SALT], blob[head + SALT:head + SALT + NONCE], blob[head + SALT + NONCE:]
    try:
        data = json.loads(AESGCM(_key(str(password), salt)).decrypt(nonce, body, MAGIC))
    except (InvalidTag, ValueError):
        raise ProfileError(WRONG) from None
    if not isinstance(data, dict):
        raise ProfileError(WRONG)
    return data


# ---- дрібне ----
def _read(name: str, kind: type):
    try:
        v = json.loads((paths.STATE / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return kind()
    return v if isinstance(v, kind) else kind()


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


def _write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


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


def collect(config, keyring_fn=_keyring, now=time.time) -> dict:
    whole, conf = config.all(), {}
    for key in CONFIG:
        v = _dig(whole, key)
        if v not in (None, {}, []):
            _put(conf, key, v)
    secrets = {}
    try:
        kr = keyring_fn()
        for account in _accounts(conf):
            if v := kr.get_password(SERVICE, account):
                secrets[account] = v
    except Exception as e:                       # noqa: BLE001 — профіль без ключів виглядав би повним, а не був би таким
        raise ProfileError("Сховище паролів Windows не відповідає: профіль без ключів не роблю. Спробуйте ще раз.") from e
    jobs_state = _read("jobs.json", dict)
    try:
        jobs = paths.JOBS.read_text(encoding="utf-8")
    except OSError:
        jobs = ""
    try:
        local = paths.SECRETS.read_text(encoding="utf-8")
    except OSError:
        local = ""
    guarded = _read("ha_protected.json", dict)
    return {
        "v": 1, "app": __version__, "made": round(now()), "config": conf, "secrets": secrets, "secrets_file": local,
        "jobs": jobs, "job_modes": sorted(k for k, v in jobs_state.items() if isinstance(v, dict) and v.get("mode") == "native"),
        "errands": [{k: e[k] for k in ERRAND if k in e} for e in _rows(_read("errands.json", list))],
        "rules": [r for r in _rows(_read("approval_rules.json", list)) if "until" not in r],
        "protected": {k: _rows(guarded.get(k), str) for k in ("patterns", "legacy")},
        "checks": _rows(_read("checks.json", dict).get("paused"), str),
        "telegram": _read("telegram.json", dict), "radio": _read("radio.json", dict), "plugins": _plugins(),
    }


# ---- перевірка вмісту ----
def _safe(name) -> bool:
    parts = str(name).split("/")
    return isinstance(name, str) and len(parts) <= 8 and all(
        _PART.match(p) and p == p.rstrip(" .") and not _DEVICE.match(p) for p in parts)      # «..» теж закінчується крапкою


def _jobs(text) -> list[dict]:
    try:
        raw = yaml.safe_load(text) if isinstance(text, str) else None
    except yaml.YAMLError as e:
        raise ProfileError(WRONG) from e
    return [j for j in _rows((raw or {}).get("jobs") if isinstance(raw, dict) else None) if j.get("id")]


def check(data: dict) -> dict:
    """Лишити від файла те, що ми знаємо, у тому вигляді, якого чекають модулі."""
    if data.get("v") != 1:
        raise ProfileError(NEWER)
    raw, conf = data.get("config") if isinstance(data.get("config"), dict) else {}, {}
    for key in CONFIG:
        v = _dig(raw, key)
        want = list if key in ("backups.records", "backups.exclude") else bool if key == "agents.enabled" else dict
        if isinstance(v, want):
            _put(conf, key, v)
    known = set(_accounts(conf))
    secrets = data.get("secrets") if isinstance(data.get("secrets"), dict) else {}
    plugins, size = {}, 0
    for pid, files in (data.get("plugins") if isinstance(data.get("plugins"), dict) else {}).items():
        if not _PLUGIN.match(str(pid)) or not isinstance(files, dict) or not all(map(_safe, files)):
            raise ProfileError("У профілі є плагін із неприпустимою назвою файла. Такий профіль не відкриваю.")
        try:
            plugins[pid] = {n: base64.b64decode(b, validate=True) for n, b in files.items()}
        except (ValueError, TypeError) as e:
            raise ProfileError(WRONG) from e
        size += sum(map(len, plugins[pid].values()))
    if size > MAX_PLUGINS:
        raise ProfileError(WRONG)
    jobs = data.get("jobs") if _jobs(data.get("jobs")) else ""
    guarded = data.get("protected") if isinstance(data.get("protected"), dict) else {}
    return {
        "app": str(data.get("app") or "")[:40], "made": data["made"] if isinstance(data.get("made"), int) else None, "config": conf,
        "secrets": {k: v for k, v in secrets.items() if k in known and isinstance(v, str) and 0 < len(v) <= 4000},
        "secrets_file": data["secrets_file"] if isinstance(data.get("secrets_file"), str) else "",
        "jobs": jobs, "job_modes": _rows(data.get("job_modes"), str),
        "errands": [{**{k: e[k] for k in ERRAND if k in e}, "paused": True} for e in _rows(data.get("errands")) if e.get("id") and e.get("title")],
        "rules": [{k: r[k] for k in ("key", "title", "target", "by", "created", "errands") if k in r} for r in _rows(data.get("rules"))
                  if isinstance(r.get("key"), str) and isinstance(r.get("title"), str) and "target" in r and "until" not in r][:100],
        "protected": {k: _rows(guarded.get(k), str) for k in ("patterns", "legacy")}, "checks": _rows(data.get("checks"), str),
        "telegram": data["telegram"] if isinstance(data.get("telegram"), dict) else {},
        "radio": data["radio"] if isinstance(data.get("radio"), dict) else {}, "plugins": plugins,
    }


def summary(p: dict) -> dict:
    """Що у профілі — для людини, без жодного секрету."""
    conf = p["config"]
    login = _login_url(p["secrets"].get(HOME_LOGIN))
    linked = bool(p["secrets"].get(HOME_TOKEN) or login)
    return {
        "app": p["app"], "made": p["made"],
        "home": (_dig(conf, "ha.name") or _dig(conf, "ha.url") or login or "") if linked else "",
        "routers": [str(r.get("name") or r.get("id")) for r in _rows(_dig(conf, "network.routers"))],
        "backups": [str(r.get("title") or r.get("id")) for r in _rows(_dig(conf, "backups.records"))],
        "jobs": [str(j.get("title") or j["id"]) for j in _jobs(p["jobs"])],
        "errands": [str(e["title"]) for e in p["errands"]],
        "rules": [f"{r['title']}: {r['target']}" if r["target"] else r["title"] for r in p["rules"]],
        "plugins": sorted(p["plugins"]), "protected": len({*p["protected"]["patterns"], *p["protected"]["legacy"]}),
        "telegram": bool(p["secrets"].get(TELEGRAM) and p["telegram"].get("chat_id")), "secrets": len(p["secrets"]) + bool(p["secrets_file"].strip()),
    }


def _login_url(raw) -> str:
    try:
        d = json.loads(raw or "")
        return str(d.get("url") or "") if isinstance(d, dict) else ""
    except ValueError:
        return ""


# ---- імпорт ----
def configured(facade) -> bool:
    """Чи є тут що затерти."""
    from .home import link
    conf = facade.config
    return bool(link.configured() or conf.get("backups.records") or conf.get("network.routers") or STAGED.exists()
                or (facade.telegram is not None and facade.telegram.describe().get("source") == "app")
                or _has_jobs() or _read("errands.json", list) or paths.SECRETS.exists()
                or (paths.PLUGINS.is_dir() and any(paths.PLUGINS.glob("*/plugin.yaml"))))


def _has_jobs() -> bool:
    try:
        return bool(_jobs(paths.JOBS.read_text(encoding="utf-8")))
    except (OSError, ProfileError):
        return paths.JOBS.exists()


def stage(p: dict, seal, keyring_fn=_keyring) -> None:
    """Секрети — у сховище, решта — у файл із печаткою до наступного старту. Не вийшло щось одне — не лишаємо нічого."""
    rest = {k: v for k, v in p.items() if k not in ("secrets", "secrets_file", "plugins")}
    rest["plugins"] = {pid: {n: base64.b64encode(b).decode("ascii") for n, b in files.items()} for pid, files in p["plugins"].items()}
    text = json.dumps(rest, ensure_ascii=False, sort_keys=True)
    done: list[tuple[str, str | None]] = []
    wrote = False
    kr = None
    try:
        kr = keyring_fn()
        for account, value in p["secrets"].items():
            done.append((account, kr.get_password(SERVICE, account)))
            kr.set_password(SERVICE, account, value)
        if p["secrets_file"].strip():
            wrote = True
            _write(paths.SECRETS, p["secrets_file"])
        if not seal.stamp(SEAL, text.encode("utf-8")):
            raise OSError("no seal")
        _write(STAGED, text)
    except Exception as e:                       # noqa: BLE001
        for account, was in reversed(done):
            try:
                kr.set_password(SERVICE, account, was) if was else kr.delete_password(SERVICE, account)
            except Exception:                    # noqa: BLE001, S110 — запису могло ще й не бути
                pass
        if wrote:
            paths.SECRETS.unlink(missing_ok=True)
        STAGED.unlink(missing_ok=True)
        raise ProfileError("Профіль не збережено: сховище паролів Windows або диск не відповідає. Тут нічого не змінилось.") from e


def apply(config, seal, log) -> str | None:
    """На старті, до двигунів: розкласти підготовлений профіль по файлах. Повертає рядок для журналу."""
    try:
        text = STAGED.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as e:                         # зайнятий: спробуємо наступного разу
        log.warning("профіль: файл імпорту не читається: %r", e)
        return None
    said = seal.check(SEAL, text.encode("utf-8"))
    if said == "off":                            # сховище паролів ще не відповідає: перевірити нічим, чекаємо наступного старту
        log.warning("профіль: сховище паролів недоступне — перенесення відкладено")
        return None
    if said != "ok":
        STAGED.replace(STAGED.with_suffix(".rejected"))
        log.error("профіль: файл імпорту змінено не через Mozok — відкинуто")
        return "Перенесення профілю відкинуто: підготовлений файл змінено не через Mozok"
    try:
        _spread(json.loads(text), config, seal)
    except OSError as e:                         # диск чи сховище: наступний старт повторить усе спочатку
        log.error("профіль: перенесення не завершено: %r", e)
        return "Перенесення профілю не завершено: диск або сховище паролів не відповіли. Mozok спробує ще раз після перезапуску"
    except Exception:                            # noqa: BLE001 — повтор дав би те саме, а ядро мусить запуститись
        log.exception("профіль: вміст не розкладено")
        STAGED.replace(STAGED.with_suffix(".rejected"))
        return "Перенесення профілю не вдалося: частину налаштувань не перенесено. Подробиці — у журналі ядра"
    STAGED.unlink(missing_ok=True)
    try:
        seal.stamp(SEAL, b"")                    # відклав копію файла — вдруге вона не подіє
    except OSError:
        pass
    log.info("профіль: налаштування перенесено")
    return "Налаштування перенесено з іншого комп'ютера. Завдання, копії й доручення стоять на паузі, плагіни вимкнені"


def _spread(p: dict, config, seal) -> None:
    # Порядок — від того, що ні на що не впливає, до налаштувань: обірваний на півдорозі імпорт наступний старт повторить.
    for pid, files in p["plugins"].items():
        for name, b in files.items():
            f = paths.PLUGINS.joinpath(pid, *name.split("/"))
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(base64.b64decode(b))
    from . import backup_records as br
    own = [br.job_id(r) for r in br.load(_dig(p["config"], "backups.records"))]
    state = _read("jobs.json", dict)
    for jid in {*own, *(str(j["id"]) for j in _jobs(p["jobs"]))}:      # пауза — раніше за самі завдання
        state[jid] = {"paused": True, **({"mode": "native"} if jid in p["job_modes"] else {})}
    _write(paths.STATE / "jobs.json", json.dumps(state, ensure_ascii=False))
    if p["jobs"]:
        _write(paths.JOBS, p["jobs"])
    for name, value in (("errands.json", p["errands"]), ("telegram.json", p["telegram"]), ("radio.json", p["radio"]),
                        ("checks.json", {"paused": sorted(p["checks"])} if p["checks"] else None)):
        if value:
            _write(paths.STATE / name, json.dumps(value, ensure_ascii=False, indent=1))
    if any(p["protected"].values()):
        from .protect import SEAL as GUARD, Protect
        have = _read("ha_protected.json", dict)
        both = {k: sorted({*p["protected"][k], *_rows(have.get(k), str)}) for k in ("patterns", "legacy")}
        mac = seal.stamp(GUARD, Protect._payload(both))
        _write(paths.STATE / "ha_protected.json", json.dumps({**both, **({"seal": mac} if mac else {})}, ensure_ascii=False, indent=1))
    if p["rules"]:
        from .agent_gateway import SEAL_RULES, Rules
        seal.stamp(SEAL_RULES, Rules._payload(p["rules"]))
        _write(paths.STATE / "approval_rules.json", json.dumps(p["rules"], ensure_ascii=False, indent=1))
    _write(paths.STATE / "setup.json", json.dumps({**_read("setup.json", dict), "started": True}))      # решту кроків доведе майстер
    from .config import _deep_merge
    for section, value in p["config"].items():
        config.set(section, _deep_merge(config.get(section) or {}, value) if isinstance(value, dict) else value)


class Profile:
    """Двері для вікна."""

    def __init__(self, facade, seal, keyring_fn=_keyring):
        self.facade, self.seal, self._kr = facade, seal, keyring_fn

    def export(self, password: str, actor: str) -> dict:
        p = collect(self.facade.config, self._kr)
        blob = lock(p, password)
        self.facade.journal.add(actor, "profile.export", True, "Профіль для перенесення збережено у файл (із ключами, під паролем)")
        return {"name": time.strftime("mozok-%Y-%m-%d.mozok"), "data": base64.b64encode(blob).decode("ascii"), "summary": summary(check(p))}

    def _open(self, data, password) -> dict:
        try:
            if not isinstance(data, str) or len(data) > MAX_FILE * 4 // 3 + 4:
                raise ValueError
            blob = base64.b64decode(data, validate=True)
        except ValueError:
            raise ProfileError(NOT_OURS) from None
        return check(unlock(blob, password if isinstance(password, str) else ""))

    def preview(self, data, password) -> dict:
        if configured(self.facade):
            raise ProfileError(BUSY)
        return {"summary": summary(self._open(data, password))}

    def bring(self, data, password, actor: str) -> dict:
        if configured(self.facade):
            raise ProfileError(BUSY)
        p = self._open(data, password)
        stage(p, self.seal, self._kr)
        self.facade.journal.add(actor, "profile.import", True, "Профіль з іншого комп'ютера прийнято: налаштування почнуть діяти після перезапуску Mozok")
        return {"summary": summary(p), "restart": True}

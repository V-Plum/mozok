"""Перенесення Mozok на інший комп'ютер одним файлом (AH-218).

Файл профілю зашифровано цілком: AES-256-GCM, ключ — з пароля через scrypt. Пароль ніде не зберігається; без нього з
файла не видно нічого, крім того, що це профіль Mozok. Зміненого файла не розшифрувати: GCM звіряє вміст.

Що їде: під'єднання до Home Assistant, роутери, сповіщення, голос, записи копій, завдання, доручення, список
захищеного, сталі дозволи агентів, вимкнені перевірки, теки плагінів — і секрети до них зі сховища Windows.
Що ні: журнал та історія, розмови, під'єднані пристрої й доступ із мережі, помічник і схвалення в Telegram (двоє
з одним ботом заважають одне одному), адаптація (AH-306), тека дому, порти.

Профіль — це чужий файл, доки власник не сказав інакше: у ньому є команди й код. Тому:
  * імпорт — лише туди, де ще нічого не налаштовано, і лише з вікна застосунку, після переліку вмісту;
  * завдання, копії й доручення стають на паузу: на старому комп'ютері вони можуть ще працювати, і дві копії в одну
    теку зіпсували б одна одну. Пауза стоїть на тих id, які ядро справді прочитає (jobs.read_defs), а id зі
    вставками {code} чи {data} не приймаються: пауза на одне ім'я не має лишити завдання під іншим;
  * плагіни лежать вимкненими, а довіра, що лишилась тут від колишнього плагіна з такою самою назвою, стирається;
  * ключі, що лишились у сховищі Windows від попередньої установки, не йдуть на адреси з файла: запис кожного
    під'єднання або береться з файла, або стирається;
  * сталі дозволи агентам діють без запиту, тому переносяться лише за окремою згодою;
  * беруться лише відомі розділи налаштувань і значення того самого виду, що й типові. Порти, тека дому й сторінки
    вікна з файла не беруться ніколи.

Імпорт має два кроки. З вікна: секрети — у сховище Windows під тимчасовими іменами (NEW), решта — у
state/profile_import.json із печаткою (seal.py); чинних ключів і налаштувань цей крок не торкається. Під час
наступного старту, ще до двигунів, ядро розкладає файли й ставить ключі на місце: живі модулі тримають свій стан у
пам'яті й переписали б його поверх. Не вийшло — усе повертається, як було; після TRIES невдач перенесення скасовується.
"""
from __future__ import annotations
import base64
import hashlib
import json
import logging
import math
import os
import pathlib
import re
import shutil
import time

import yaml

from . import __version__, agent_roles, jobs_state, paths

MAGIC = b"MOZOK-PROFILE-1\n"                 # він же каже, як саме виведено ключ: параметри з файла не беруться
SALT, NONCE = 16, 12
MIN_PASSWORD = 10
MAX_PLUGINS, MAX_FILE = 8 << 20, 32 << 20
STAGED, SEAL = paths.STATE / "profile_import.json", "profile_import"
STAGED_SECRETS, TRIED = paths.STATE / "profile_secrets.yaml", paths.STATE / "profile_import.tries"
TRIES, UNDO = 3, "profile_undo"
PAUSES = (0.3, 1.0)                          # відкат не вдався — ще дві спроби одразу: файл найчастіше тримає антивірус, і то частку секунди
SERVICE = "Mozok"
NEW = "profile-new:"                         # ключі з файла, доки перенесення не почалось
BEFORE = "profile-before:"                   # ключі, що лежали тут до перенесення, — доки воно не завершилось
KEYS = paths.STATE / "profile_keys.json"     # назви записів (не ключі), які імпорт кладе в сховище: щоб прибрати їх і після обриву
BAD_CONF = "У профілі є налаштування, яких Mozok не розуміє. Такий профіль не відкриваю."
HOME_TOKEN, HOME_LOGIN, TELEGRAM = "home-assistant-token", "home-assistant-login", "telegram-bot-token"

# Розділи config.yaml, які переносяться. Решта — про цей комп'ютер (http, house, agents.host_port) або вирішується наново.
CONFIG = ("ha", "mqtt", "network", "voice", "backups.records", "backups.exclude", "plugins.settings", "vitals", "incidents",
          "engines.watchdog", "agents.enabled", "agents.errand_allow", "agents.provider")
ERRAND = ("id", "title", "prompt", "weekly", "daily", "cwd", "model", "effort", "budget", "created", "role", "provider")      # невідома роль лишається: таке доручення не запускається, доки її не виберуть
_PLUGIN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_PART = re.compile(r'^[^<>:"/\\|?*\x00-\x1f]{1,120}$')
_JOB = re.compile(r"[^{}\x00-\x1f]{1,120}")
_NAME = re.compile(r"[\w\- ][\w\-. ]{0,59}")
_DEVICE = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.I)

WRONG = "Пароль не підходить або файл пошкоджено."
NOT_OURS = "Це не файл профілю Mozok."
NEWER = "Цей профіль зробила новіша версія Mozok. Спершу оновіть Mozok тут."
BAD_FILE = "Файл {} не читається. Виправте його або приберіть, тоді зберігайте профіль."
CLASH = "Завдання «{}» має той самий id, що й копія: замість копії виконувалась би його команда. Змініть id у jobs.yaml."
BAD_JOB = "У профілі є завдання або копія, яких Mozok не розуміє. Такий профіль не відкриваю."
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
    except (InvalidTag, ValueError, RecursionError):
        raise ProfileError(WRONG) from None
    if not isinstance(data, dict):
        raise ProfileError(WRONG)
    return data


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


def _tmp(path: pathlib.Path) -> pathlib.Path:
    return path.with_name(path.name + ".tmp")


def _write(path: pathlib.Path, data: str | bytes) -> None:
    """Файл змінюється цілком або ніяк; після збою поруч не лишається копії (у ній можуть бути паролі)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with _tmp(path).open("wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
            f.flush()
            os.fsync(f.fileno())
        _tmp(path).replace(path)
    except BaseException:
        try:
            _tmp(path).unlink(missing_ok=True)
        except OSError:
            pass
        raise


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
    jobs_state, guarded = _own("jobs.json", dict), _own("ha_protected.json", dict)
    return {
        "v": 1, "app": __version__, "made": round(now()), "config": conf, "secrets": secrets, "secrets_file": _text(paths.SECRETS),
        "jobs": _own_jobs(), "job_modes": sorted(k for k, v in jobs_state.items() if isinstance(v, dict) and v.get("mode") == "native"),
        "errands": [{k: e[k] for k in ERRAND if k in e} for e in _rows(_own("errands.json", list))],
        "rules": [r for r in facade.gateway.rules.list() if "until" not in r],
        "protected": {k: _rows(guarded.get(k), str) for k in ("patterns", "legacy")},
        "checks": _rows(_own("checks.json", dict).get("paused"), str),
        "telegram": _own("telegram.json", dict), "radio": _own("radio.json", dict), "plugins": _plugins(),
    }


# ---- перевірка вмісту ----
def _safe(name) -> bool:
    parts = str(name).split("/")
    return isinstance(name, str) and len(parts) <= 8 and all(
        _PART.match(p) and p == p.rstrip(" .") and not _DEVICE.match(p) for p in parts)      # «..» теж закінчується крапкою


def _tangled(files) -> bool:
    """Та сама назва двічі (Windows не розрізняє великих літер) або файл там, де інший файл має теку."""
    names = [n.lower() for n in files]
    folders = {"/".join(n.split("/")[:i]) for n in names for i in range(1, n.count("/") + 1)}
    return len(set(names)) != len(names) or bool(folders & set(names))


def _number(v, low: float, high: float) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and low <= v <= high


def _typed(value: dict, like: dict) -> dict:
    """Значення не того виду, що типове, лишається типовим: на рядку замість числа ядро впало б на кожному старті."""
    out = {}
    for k, v in value.items():
        d = like.get(k)
        if _number(d, -math.inf, math.inf) and isinstance(v, str) and re.fullmatch(r"[0-9]{1,8}", v):
            v = int(v)                           # port: "8883" ядро теж розуміє
        if isinstance(d, dict):
            if isinstance(v, dict):
                out[k] = _typed(v, d)
        elif d is None or (_number(v, 1, 65535 if k == "port" else 10 ** 7) if _number(d, -math.inf, math.inf) else type(v) is type(d)):
            out[k] = v
    return out


_JOB_TEXT = ("id", "title", "kind", "task", "category", "risk", "cwd", "summary", "daily", "weekly", "match", "group")
_JOB_FLAG = ("manual", "service", "catch_up", "start_paused", "watch")


def _plain_job(d: dict) -> bool:
    """Кожне поле — того виду, на який чекає ядро: інакше такт завдань падав би щоразу, а з ним копії й доручення."""
    return all(isinstance(d[k], str) for k in _JOB_TEXT if d.get(k) is not None) \
        and all(isinstance(d[k], bool) for k in _JOB_FLAG if d.get(k) is not None) \
        and all(isinstance(x, str) for x in d.get("command") or []) \
        and all(_number(d[k], 1, 10 ** 8) for k in ("every_sec", "timeout_sec") if d.get(k) is not None)


def _jobs(rows) -> list[dict]:
    """Завдання з файла — лише такі, що ядро прочитає їх саме під цими id."""
    from .jobs import read_defs
    if rows in (None, "", []):
        return []
    try:
        if not isinstance(rows, list) or len(rows) > 500:
            raise ValueError("jobs")
        for d in rows:
            if not isinstance(d["id"], str) or not _JOB.fullmatch(d["id"]):
                raise ValueError("id")
            for part in (d, d.get("native") or {}):
                if not _plain_job(part):
                    raise ValueError(d["id"])
        if set(read_defs(rows)) != {d["id"] for d in rows}:
            raise ValueError("id")
    except Exception as e:                       # noqa: BLE001 — чужий вміст: будь-яка несподіванка — відмова
        raise ProfileError(BAD_JOB) from e
    return rows


def _records(rows: list) -> list[dict]:
    """Копії з файла: перевірені, з id завдання, на яке ляже пауза."""
    from . import backup_records as br
    out = br.load(rows)
    known = ("id", "title", "type", "sources", "dest", "schedule", "exclude", "keep", "max_gb", "job", "prefix", "tag", "attach", "export_tasks")
    for r in out:
        if not all(isinstance(r.get(k, "x"), str) and p.fullmatch(r.get(k, "x")) for k, p in (("job", _JOB), ("prefix", _NAME), ("tag", _NAME))):
            raise ProfileError(BAD_JOB)
    return [{k: r[k] for k in known if k in r} for r in out]


def _shapes(conf: dict) -> None:
    """Вкладене в налаштуваннях: рядки замість списків і словників валили б мережу чи голос у кожному такті."""
    net = conf.get("network")
    if isinstance(net, dict):
        text = ("id", "type", "url", "user", "name", "model", "version")
        rows = net.get("routers") or []
        if not isinstance(rows, list) or not all(
                isinstance(r, dict) and isinstance(r.get("id"), str) and re.fullmatch(r"[\w-]{1,60}", r["id"])
                and re.match(r"https?://\S", r["url"] if isinstance(r.get("url"), str) else "")
                and all(isinstance(r[k], str) for k in text if r.get(k) is not None) and isinstance(r.get("options") or {}, dict) for r in rows):
            raise ProfileError(BAD_CONF)
        for k, kind in (("ignored", dict), ("protected", str)):
            if k in net:
                net[k] = _rows(net[k], kind)
    if isinstance(conf.get("voice"), dict):
        from .voice import DEFAULT
        voice = conf["voice"] = _typed(conf["voice"], DEFAULT)
        for side in ("stt", "tts"):
            if side in voice:
                voice[side] = {k: v for k, v in voice[side].items() if v is None or isinstance(v, (str, int, float))}
        if "words" in voice:
            voice["words"] = _rows(voice["words"], str)
        if not isinstance(voice.get("chat", ""), str):
            del voice["chat"]


def check(data: dict) -> dict:
    """Лишити від файла те, що ми знаємо, у тому вигляді, якого чекають модулі."""
    if data.get("v") != 1:
        raise ProfileError(NEWER)
    raw, conf = data.get("config") if isinstance(data.get("config"), dict) else {}, {}
    for key in CONFIG:
        v = _dig(raw, key)
        want = list if key in ("backups.records", "backups.exclude") else bool if key == "agents.enabled" else str if key in ("agents.errand_allow", "agents.provider") else dict
        if isinstance(v, want):
            _put(conf, key, v)
    from .config import DEFAULTS
    conf = _typed(conf, DEFAULTS)
    if isinstance(conf.get("ha"), dict):
        conf["ha"].pop("vm", None)
    if (rows := _dig(conf, "backups.records")) is not None:
        conf["backups"]["records"] = _records(rows)
    _shapes(conf)
    from .errand_allow import POLICIES, errand_agent
    if _dig(conf, "agents.errand_allow") not in (None, *POLICIES) or _dig(conf, "agents.provider") not in (None, "", *errand_agent.PROVIDERS):
        raise ProfileError(BAD_CONF)
    known = set(_accounts(conf))
    jobs = _jobs(data.get("jobs"))
    from . import backup_records as br, backup_verify
    taken = {backup_verify.JOB, *(br.job_id(r) for r in br.load(_dig(conf, "backups.records")))}
    if clash := next((d["id"] for d in jobs if d["id"] in taken), None):
        raise ProfileError(CLASH.format(clash))
    secrets = data.get("secrets") if isinstance(data.get("secrets"), dict) else {}
    plugins, size = {}, 0
    for pid, files in (data.get("plugins") if isinstance(data.get("plugins"), dict) else {}).items():
        if not _PLUGIN.fullmatch(str(pid)) or _DEVICE.match(pid) or not isinstance(files, dict) or not all(map(_safe, files)) or _tangled(files):
            raise ProfileError("У профілі є плагін із неприпустимою назвою файла. Такий профіль не відкриваю.")
        try:
            plugins[pid] = {n: base64.b64decode(b, validate=True) for n, b in files.items()}
        except (ValueError, TypeError) as e:
            raise ProfileError(WRONG) from e
        size += sum(map(len, plugins[pid].values()))
    if size > MAX_PLUGINS:
        raise ProfileError(WRONG)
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


def _runs(j: dict) -> str:
    """Що саме запустить ядро: для задачі Планувальника — вона й команда блока native, а не будь-що інше з рядка."""
    if j["kind"] == "native":
        return " ".join(j["command"])
    return " · ".join(x for x in (str(j["task"]), " ".join((j.get("native") or {}).get("command") or [])) if x)


def _where(j: dict) -> str:
    """Тека, з якої піде команда: «python x.py» без неї не каже, котрий x.py."""
    cwd = (j["kind"] == "wintask" and (j.get("native") or {}).get("cwd")) or j.get("cwd")      # у власного завдання ядро блока native не читає
    return f" [{cwd}]" if cwd else ""


def _free(j: dict) -> bool:
    """Чи запускали б агенти це завдання без запиту. Діє й ризик із блока native (jobs._eff)."""
    return "safe" in (j.get("risk"), (j.get("native") or {}).get("risk"))


def _voice(conf: dict) -> str:
    v = conf.get("voice") if isinstance(conf.get("voice"), dict) else {}
    if not v.get("enabled"):
        return ""
    who = [str(p) for side in ("stt", "tts") if (p := _dig(v, f"{side}.provider"))]
    return " · ".join(dict.fromkeys([*who, *([str(v["target"])] if v.get("target") else [])])) or "Mozok"


def _line(title, more) -> str:
    more = " ".join(str(more or "").split())
    more = more if len(more) <= 400 else more[:400] + f"… (+{len(more) - 400})"
    return f"{title or ''} → {more}" if more else str(title or "")


def summary(p: dict) -> dict:
    """Що у профілі — для людини, яка вирішує, чи приймати файл: не лише назви, а й куди, якою командою, який саме дозвіл."""
    from . import backup_records as br
    from .config import DEFAULTS
    conf = p["config"]
    from .home import _login
    login = (_login(p["secrets"].get(HOME_LOGIN)) or {}).get("url")      # вхід, якого ядро не прийме, адреси не дає
    name, url = _dig(conf, "ha.name"), login or _dig(conf, "ha.url")
    return {
        "app": p["app"], "made": p["made"],
        "home": _line(name or url, url if name else ""),
        "routers": [_line(r.get("name") or r.get("id"), r.get("url")) for r in _rows(_dig(conf, "network.routers"))],
        "backups": [_line(r["title"], br.where(r)) for r in _rows(_dig(conf, "backups.records"))],
        "jobs": [_line(j.get("title") or j["id"], _runs(j) + _where(j)) for j in p["jobs"]],
        "free_jobs": [_line(j.get("title") or j["id"], j["id"]) for j in p["jobs"] if _free(j)],
        "mqtt": _line(_dig(conf, "mqtt.host") or DEFAULTS["mqtt"]["host"], _dig(conf, "mqtt.base_topic") or DEFAULTS["mqtt"]["base_topic"]) if _dig(conf, "mqtt.enabled") else "",
        "voice": _voice(conf), "errand_rules": [r["title"] for r in p["rules"] if r.get("errands") is True],
        # нагляд, який із цим профілем мовчатиме: інакше «Telegram → чат» виглядав би як робочі сповіщення
        "muted": [k for k, on in (("watchdog", _dig(conf, "engines.watchdog.enabled")), ("notify", _dig(conf, "engines.watchdog.notify")),
                                  ("incidents", _dig(conf, "incidents.enabled"))) if on is not None and not on],
        "checks": sorted(p["checks"]), "ignored": [_line(r.get("name") or r.get("id"), r.get("comment")) for r in _rows(_dig(conf, "network.ignored"))],
        "chat": str(p["telegram"].get("chat_id") or ""), "errand_allow": _dig(conf, "agents.errand_allow") or "",
        "errands": [_line(str(e["title"]) + (f" (роль: {agent_roles.title(agent_roles.role_of(e))})" if "role" in e else ""), e.get("prompt")) for e in p["errands"]],
        "rules": [_line(r["title"], r["key"]) for r in p["rules"]],
        "plugins": sorted(p["plugins"]), "protected": len({*p["protected"]["patterns"], *p["protected"]["legacy"]}),
        "telegram": bool(p["secrets"].get(TELEGRAM) and p["telegram"].get("chat_id")), "secrets": len(p["secrets"]) + bool(p["secrets_file"].strip()),
    }


# ---- імпорт ----
def pending() -> bool:
    """Профіль прийнято, але його ще не розкладено: чекає перезапуску."""
    return STAGED.exists() and not _over


def cancelled() -> bool:
    """Перенесення скасовано, але повернути, як було, має ще перезапуск."""
    return pending() and _cancelled


_cancelled = False
_over = False                                    # імпорт закінчено, хоч сам файл зайнятий і ще лежить


def configured(facade) -> bool:
    """Чи є тут що затерти."""
    from .home import link
    try:
        taken = _taken(facade.config)
    except OSError:                              # зайнятий файл — теж чиєсь
        taken = True
    return bool(link.configured() or pending() or taken
                or (facade.telegram is not None and facade.telegram.describe().get("source") == "app"))


def _taken(config) -> bool:
    """Те саме лише за файлами: на старті, поки модулів ще немає, а сховище вже тримає ключі з профілю."""
    _peek(paths.JOBS)
    guarded = _there("ha_protected.json", dict)
    return bool(any(config.get(k) for k in ("ha.url", "backups.records", "network.routers", "voice.stt", "voice.tts", "mqtt.enabled"))
                or _has_jobs() or paths.SECRETS.exists() or (paths.STATE / "telegram.json").exists()
                or any([_there(n, list) for n in ("errands.json", "approval_rules.json")]) or guarded.get("patterns") or guarded.get("legacy")
                or (paths.PLUGINS.is_dir() and any(paths.PLUGINS.glob("*/plugin.yaml"))))


def _there(name: str, kind: type):
    """Свій файл стану: зіпсований — теж чиєсь (непорожнє), зайнятий — OSError: «порожньо» було б здогадом."""
    raw = _peek(paths.STATE / name)
    try:
        v = kind() if raw is None else json.loads(raw)
    except ValueError:
        v = None
    return v if isinstance(v, kind) else [name] if kind is list else {"patterns": [name]}


def _has_jobs() -> bool:
    try:
        return bool(_own_jobs())
    except ProfileError:                         # є, але не читається: це теж чиєсь
        return True


def _names() -> list[str]:
    """Записи сховища, які поклав імпорт (і той, що обірвався). Не прочиталось — OSError: «нічого» було б неправдою."""
    try:
        v = json.loads(KEYS.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return []
    return [a for a in v if isinstance(a, str)] if isinstance(v, list) else []


def _off(kr, account: str) -> None:
    if kr.get_password(SERVICE, account):
        kr.delete_password(SERVICE, account)


def _keys_in(kr, config: dict) -> None:
    """Ключі з файла — на місце; чинні спершу відкладаємо. Запис без ключа у файлі стирається: старий ключ на нову адресу не піде."""
    for a in _accounts(config):
        new, now = kr.get_password(SERVICE, NEW + a), kr.get_password(SERVICE, a)
        if now:
            kr.set_password(SERVICE, BEFORE + a, now)
        if new:
            kr.set_password(SERVICE, a, new)
        elif now:
            kr.delete_password(SERVICE, a)


def _keys_back(kr, had: dict) -> None:
    """Повернути ключі, як було. had — {запис: чи був тут ключ}. Ключ, який відтоді змінила людина, не чіпаємо; повтор нічого не псує."""
    for a, was in had.items():
        new, now, old = (kr.get_password(SERVICE, x + a) for x in (NEW, "", BEFORE))
        ours = now == new or not (now or new)
        if was and old:
            if ours:
                kr.set_password(SERVICE, a, old)
            kr.delete_password(SERVICE, BEFORE + a)
        elif not was and new and ours:
            kr.delete_password(SERVICE, a)


def _junk() -> list[pathlib.Path]:
    """Проміжні файли, які без STAGED уже нічого не означають. KEYS тут немає: він іде останнім, після сховища."""
    return [STAGED_SECRETS, TRIED, *map(_tmp, (STAGED, STAGED_SECRETS, TRIED, KEYS))]


def _tidy(seal, log) -> bool:
    """Прибрати сліди закінченого імпорту. Обірветься — доробить наступний старт. False — якийсь файл лишився."""
    gone = True
    for f in _junk():
        try:
            f.unlink(missing_ok=True)
        except OSError as e:
            gone = False
            log.warning("профіль: %s не прибрано: %r", f.name, e)
    try:
        kr = seal.vault()
        for a in _names():
            _off(kr, NEW + a)
            _off(kr, BEFORE + a)
        seal.put_macs({SEAL: None, UNDO: None})
        KEYS.unlink(missing_ok=True)
    except Exception as e:                       # noqa: BLE001 — список назв лишився: прибере наступний старт
        log.warning("профіль: тимчасові ключі зі сховища ще не прибрано: %r", e)
    return gone


def cancel(seal, log) -> bool:
    """Закінчити імпорт: перенесений, скасований чи відкинутий. Чинних файлів і ключів не чіпає.

    Межа одна — зникає STAGED (або, якщо файл зайнятий, його печатка разом із печаткою відкату). До неї не стерто нічого,
    після неї наступний старт уже нічого не переносить і не відкочує, а лише прибирає. False — щось лишилось."""
    global _over
    try:
        STAGED.unlink(missing_ok=True)
    except OSError as e:
        log.warning("профіль: %s не прибрано: %r", STAGED.name, e)
        try:
            seal.put_macs({SEAL: None, UNDO: None})
        except OSError:
            try:
                _write(TRIED, json.dumps({"over": True}))
                _over = True                     # мовчить і сховище: наступному старту скаже цей запис
            except OSError:
                pass
            return False
        _over = True                             # у файлі паролів немає, і наступний старт його прибере
        return _tidy(seal, log)
    return _tidy(seal, log)


def stage(p: dict, seal, keyring_fn=_keyring) -> None:
    """Секрети — у сховище під тимчасовими іменами, решта — у файл із печаткою до наступного старту."""
    global _over
    rest = {k: v for k, v in p.items() if k not in ("secrets", "secrets_file", "plugins")}
    rest["plugins"] = {pid: {n: base64.b64encode(b).decode("ascii") for n, b in files.items()} for pid, files in p["plugins"].items()}
    text = json.dumps(rest, ensure_ascii=False, sort_keys=True)
    accounts = _accounts(p["config"])
    try:
        kr, stale = keyring_fn(), _names()
        _write(KEYS, json.dumps(sorted({*accounts, *stale})))      # раніше за ключі: обірветься далі — буде що прибрати
        for a in {*accounts, *stale}:
            if value := p["secrets"].get(a) if a in accounts else None:
                kr.set_password(SERVICE, NEW + a, value)
            else:
                _off(kr, NEW + a)
            _off(kr, BEFORE + a)                 # лишок давнього імпорту: свіжий відкат не має прийняти його за свій
        for f in _junk():
            f.unlink(missing_ok=True)
        if p["secrets_file"].strip():
            _write(STAGED_SECRETS, p["secrets_file"])
        if not seal.stamp(SEAL, text.encode("utf-8")):
            raise OSError("no seal")
        _write(STAGED, text)
        _over = False
    except Exception as e:                       # noqa: BLE001
        cancel(seal, logging.getLogger("aihome_cc"))
        raise ProfileError("Профіль не збережено: сховище паролів або диск не відповідає. Тут нічого не змінилось.") from e


def apply(config, seal, log) -> str | None:
    """На старті, до двигунів: розкласти підготовлений профіль по файлах. Повертає рядок для журналу."""
    global _cancelled
    _cancelled = False
    try:
        raw = STAGED.read_bytes()
    except FileNotFoundError:
        if any(f.exists() for f in (KEYS, *_junk())):      # прийняття чи прибирання обірвалось: доробляємо
            _tidy(seal, log)
        return None
    except OSError as e:           # зайнятий: спробуємо наступного разу
        log.warning("профіль: файл імпорту не читається: %r", e)
        return WAITS
    if _ended():
        cancel(seal, log)
        return None
    said = seal.check(SEAL, raw)
    if said == "off":                            # сховище паролів ще не відповідає: перевірити нічим, чекаємо наступного старту
        log.warning("профіль: сховище паролів недоступне — перенесення відкладено")
        return WAITS
    try:
        tries, undo = _tries(seal)
    except OSError as e:                         # що повертати, зараз не дізнатись: «нічого» було б неправдою
        log.warning("профіль: запис про минулу спробу не читається: %r", e)
        return WAITS
    whole, mine = _back(undo, config, seal, log) if undo else (True, False)
    if whole and said == "new":                  # печатки вже немає: імпорт закінчено (файл тоді був зайнятий) або його скасувала людина
        cancel(seal, log)
        return (CANCELLED_MINE if mine else CANCELLED) if undo else None
    if not whole:
        if said == "new":
            _cancelled = True
            return CANCEL_WAITS
        return WAITS                             # минула спроба обірвалась посередині, а повернути, як було, ще не вийшло: паузи лишились
    if said != "ok":
        log.error("профіль: файл імпорту змінено не через Mozok — відкинуто")
        return _close(seal, log, "Перенесення профілю відкинуто: підготовлений файл змінено не через Mozok")
    p = json.loads(raw)
    same = isinstance(p.get("plugins"), dict) and any((paths.PLUGINS / pid).exists() for pid in p["plugins"])
    try:
        taken = mine or same or _taken(config)
    except OSError as e:
        log.warning("профіль: не видно, чи тут уже щось налаштовано: %r", e)
        return WAITS
    if taken:                                    # між прийняттям і перезапуском тут щось налаштували: своє важливіше
        return _close(seal, log, "Перенесення профілю скасовано: доки воно чекало перезапуску, тут уже щось налаштували")
    undo, n = None, tries + 1
    try:
        plan = _plan(p, config)
        was = _remember(config, p, plan, seal)
        _note(seal, n, was)
        undo = was
        _spread(plan, config, seal)
        _keys_in(seal.vault(), p["config"])
    except Exception as e:                       # noqa: BLE001 — ядро мусить запуститись, а місце лишитись таким, як було
        log.exception("профіль: вміст не розкладено")
        if undo is not None and not _back(undo, config, seal, log)[0]:
            return AGAIN                         # запис для відкату лишається на диску, доки він не вдасться
        if n < TRIES and not isinstance(e, (ValueError, TypeError, KeyError)):      # вміст не той — повторювати нічого
            try:
                _note(seal, n, None)
            except OSError:                      # не записалось — старий запис відкату ще раз поверне те саме: це безпечно
                pass
            return AGAIN
        return _close(seal, log, FAILED)
    log.info("профіль: налаштування перенесено")
    return _close(seal, log, "Налаштування перенесено з іншого комп'ютера. Завдання, копії й доручення стоять на паузі, плагіни вимкнені")


def _close(seal, log, text: str) -> str:
    """Закінчити імпорт. Не вдалось навіть позначити кінець — наступний старт візьметься за нього знову, тож і кажемо так."""
    cancel(seal, log)
    return AGAIN if pending() else text


def _ended() -> bool:
    try:
        return json.loads(TRIED.read_text(encoding="utf-8")).get("over") is True
    except (OSError, ValueError, AttributeError):
        return False


CANCELLED = "Перенесення профілю скасовано, тут усе, як було"
CANCEL_WAITS = "Перенесення профілю скасовано, але повернуто ще не все: диск або сховище паролів не відповіли. Mozok спробує після перезапуску"
CANCELLED_MINE = "Перенесення профілю скасовано. Те, що ви відтоді змінили самі, лишилось"


WAITS = "Перенесення профілю чекає: диск або сховище паролів ще не відповіли. Mozok спробує після перезапуску"
AGAIN = "Перенесення профілю не завершено: диск або сховище паролів не відповіли. Mozok спробує ще раз після перезапуску"
FAILED = "Перенесення профілю не вдалося, тут усе лишилось, як було. Подробиці — у журналі ядра"


def _note(seal, n: int, undo: dict | None) -> None:
    text = json.dumps({"n": n, "undo": undo})
    seal.stamp(UNDO, text.encode("utf-8"))
    _write(TRIED, text)


def _tries(seal) -> tuple[int, dict | None]:
    """(скільки разів пробували, що повернути після останньої спроби).

    OSError — зараз не дізнатись. Печатка не сходиться лише тоді, коли запис обірвався до початку спроби: повертати нічого."""
    try:
        text = TRIED.read_text(encoding="utf-8")
    except (FileNotFoundError, ValueError):
        return 0, None
    said = seal.check(UNDO, text.encode("utf-8"))
    if said == "off":
        raise OSError("vault")
    try:
        d = json.loads(text)
        return int(d["n"]), d["undo"] if said == "ok" else None
    except (ValueError, TypeError, KeyError):
        return 0, None


def _files(config) -> dict[str, pathlib.Path]:
    """Файли, які змінюються цілком. config.yaml і jobs.json — окремо: у них поруч лежить і наше, і людини."""
    names = ("errands.json", "telegram.json", "radio.json", "checks.json", "ha_protected.json", "approval_rules.json", "plugins.json", "setup.json")
    return {"jobs": paths.JOBS, "secrets": paths.SECRETS, **{n: paths.STATE / n for n in names}}


def _seals() -> dict[str, str]:
    from .standing_rules import SEAL_RULES
    from .plugins import SEAL as PLUGINS
    from .protect import SEAL as GUARD
    return {"approval_rules.json": SEAL_RULES, "plugins.json": PLUGINS, "ha_protected.json": GUARD}


def _peek(f: pathlib.Path) -> bytes | None:
    """Вміст; None — файла немає. Зайнятий — OSError: «невідомо» не дорівнює «змінено»."""
    try:
        return f.read_bytes()
    except FileNotFoundError:
        return None


def _print(name: str, data: bytes) -> str:
    """Відбиток вмісту. Печатку всередині файла не рахуємо: до запису її ще немає."""
    if name in _seals():
        try:
            data = json.dumps({k: v for k, v in json.loads(data).items() if k != "seal"}).encode()
        except (ValueError, AttributeError):
            pass
    return hashlib.sha256(data).hexdigest()


def _part(v) -> str:
    return hashlib.sha256(json.dumps(v, default=str).encode()).hexdigest()


def _plan(p: dict, config) -> dict:
    """Усе, що ляже на диск, — ще до першого запису: відкат має знати наше в обличчя."""
    from . import backup_records as br, backup_verify
    from .standing_rules import Rules
    from .config import _deep_merge
    from .jobs import read_defs
    from .plugins import Plugins
    from .protect import Protect

    def dump(v) -> bytes:
        return json.dumps(v, ensure_ascii=False, indent=1).encode("utf-8")
    files, sealed = {}, {}
    if p["plugins"]:                             # довіра від колишнього плагіна з тією самою назвою
        files["plugins.json"], sealed["plugins.json"] = dump({"_v": 2, "on": {}, "trusted": []}), Plugins._payload({}, [])
    records = br.load(_dig(p["config"], "backups.records"))
    if p["jobs"]:
        files["jobs"] = yaml.safe_dump({"jobs": p["jobs"]}, allow_unicode=True, sort_keys=False).encode("utf-8")
    held = {*(br.job_id(r) for r in records), *(read_defs(yaml.safe_load(files["jobs"])["jobs"]) if p["jobs"] else ()), *([backup_verify.JOB] if records else [])}
    for name, value in (("errands.json", p["errands"]), ("telegram.json", p["telegram"]), ("radio.json", p["radio"]),
                        ("checks.json", {"paused": sorted(p["checks"])} if p["checks"] else None)):
        if value:
            files[name] = dump(value)
    if any(p["protected"].values()):
        have = _read("ha_protected.json", dict)
        both = {k: sorted({*p["protected"][k], *_rows(have.get(k), str)}) for k in ("patterns", "legacy")}
        files["ha_protected.json"], sealed["ha_protected.json"] = dump(both), Protect._payload(both)
    if p["rules"]:
        files["approval_rules.json"], sealed["approval_rules.json"] = dump(p["rules"]), Rules._payload(p["rules"])
    files["setup.json"] = json.dumps({**_read("setup.json", dict), "started": True}).encode("utf-8")      # решту кроків доведе майстер
    if (secrets := _peek(STAGED_SECRETS)) is not None:
        files["secrets"] = secrets
    return {"files": files, "sealed": sealed,
            "held": {jid: {"paused": True, **({"mode": "native"} if jid in p["job_modes"] else {})} for jid in sorted(held)},
            "config": {s: _deep_merge(config.get(s) or {}, v) if isinstance(v, dict) else v for s, v in p["config"].items()},
            "plugins": {pid: {n: base64.b64decode(b) for n, b in inside.items()} for pid, inside in p["plugins"].items()}}


def _remember(config, p: dict, plan: dict, seal) -> dict:
    """Що тут лежало до розкладання і що кладемо ми. Не прочиталось — далі не йдемо (OSError)."""
    macs = seal.macs()
    try:
        kr = seal.vault()
        had = {a: bool(kr.get_password(SERVICE, a)) for a in _accounts(p["config"])}
    except Exception as e:                       # noqa: BLE001 — помилки сховища мають які завгодно типи
        raise OSError("vault") from e

    def was(f):
        return None if (b := _peek(f)) is None else base64.b64encode(b).decode("ascii")
    where = _files(config)
    return {"keys": had, "files": {n: {"was": was(where[n]), "ours": _print(n, b)} for n, b in plan["files"].items()},
            "config": {"was": was(config.path), "ours": {s: _part(v) for s, v in plan["config"].items()}},
            "held": {"was": was(paths.STATE / "jobs.json"), "ours": plan["held"]},
            "plugins": {pid: {n: _print("", b) for n, b in inside.items()} for pid, inside in plan["plugins"].items()},
            "macs": {n: macs.get(label) for n, label in _seals().items() if n in plan["sealed"]}}


def _reset(f: pathlib.Path, was: bytes | None) -> None:
    f.unlink(missing_ok=True) if was is None else _write(f, was)


def _undo(rec: dict, config, seal, log) -> tuple[bool, bool]:
    """Повернути, як було: (чи повернулось усе, чи знайшлось змінене людиною).

    Кожну річ судимо окремо: досі така, якою її поклали ми, — повертаємо; уже така, як була, — готово; будь-яка інша —
    її відтоді змінила людина, і вона лишається. Тому повтор безпечний, скільки б разів не обривалось."""
    from .config import DEFAULTS, _deep_merge
    whole, mine, acts = True, False, True

    def bytes_of(v):
        return None if v is None else base64.b64decode(v)

    def failed(what, e):
        nonlocal whole
        whole = False
        log.error("профіль: %s не повернуто: %r", what, e)
    where, macs = _files(config), {}
    try:                                         # недописане тим самим обривом; живий вміст тут не лежить
        for f in (config.path, paths.STATE / "jobs.json", *where.values()):
            _tmp(f).unlink(missing_ok=True)
    except OSError as e:
        failed("проміжний файл", e)
    # config і jobs — перед jobs.json: у ньому паузи, і зняти їх можна лише після того, як завдання й копії справді прибрано
    try:
        was, now, own = bytes_of(rec["config"]["was"]), _peek(config.path), rec["config"]["ours"]
        if now != was:
            old = _deep_merge(DEFAULTS, yaml.safe_load(was or b"") or {})
            cur = _deep_merge(DEFAULTS, yaml.safe_load(now or b"") or {})
            for s in own:
                if s in cur and _part(cur[s]) == own[s]:
                    cur = {k: v for k, v in cur.items() if k != s} if s not in old else {**cur, s: old[s]}
            if cur == old:
                _reset(config.path, was)
            else:
                mine, acts = True, cur.get("backups") == old.get("backups")
                _write(config.path, yaml.safe_dump(cur, allow_unicode=True, sort_keys=False))
    except OSError as e:
        acts = False
        failed("config", e)
    except (ValueError, TypeError, AttributeError, yaml.YAMLError) as e:      # такий файл писали не ми
        mine, acts = True, False
        log.warning("профіль: config.yaml змінено й не читається: %r", e)
    for n, d in rec["files"].items():
        try:
            was, now = bytes_of(d["was"]), _peek(where[n])
            if now != was:
                if now is None or _print(n, now) != d["ours"]:
                    mine = mine or n not in ("setup.json", "radio.json")      # ці ядро пише й саме
                    acts = acts and n != "jobs"
                    continue
                _reset(where[n], was)
            if n in rec["macs"]:                 # печатка — слідом за своїм файлом: у зміненого людиною вона вже його
                macs[n] = rec["macs"][n]
        except OSError as e:
            acts = acts and n != "jobs"
            failed(n, e)
    if acts:
        f = paths.STATE / "jobs.json"
        try:
            was, now = bytes_of(rec["held"]["was"]), _peek(f)
            if was is None:                      # стану тут не було, тож і копії: інакше ядро взяло б чужі паузи з неї
                jobs_state.last(f).unlink(missing_ok=True)
            if now not in (was, None):
                old, cur = json.loads(was or b"{}"), json.loads(now)
                for jid, put in rec["held"]["ours"].items():
                    if cur.get(jid) == put:
                        cur.pop(jid)
                        cur.update({jid: old[jid]} if jid in old else {})
                _reset(f, was) if cur == old else _write(f, json.dumps(cur, ensure_ascii=False))
        except OSError as e:
            failed("jobs.json", e)
        except (ValueError, TypeError, AttributeError):
            pass                                 # не наш
    else:
        log.error("профіль: завдання чи копії з файла не прибрано, тож вони лишаються на паузі")
    for pid, inside in rec["plugins"].items():
        d = paths.PLUGINS / pid
        try:
            ours = {d.joinpath(*n.split("/")): h for n, h in inside.items()}
            spare = {_tmp(f) for f in ours}
            for f in (x for x in d.rglob("*") if x.is_file() and x not in spare):
                if f not in ours or _print("", f.read_bytes()) != ours[f]:
                    mine = True                  # тут уже плагін людини, хоч назва й та сама
                    break
            else:
                if d.exists():
                    shutil.rmtree(d)
        except OSError as e:
            failed(pid, e)
    try:
        seal.put_macs({_seals()[n]: m for n, m in macs.items()})
    except OSError as e:
        failed("печатки", e)
    try:
        _keys_back(seal.vault(), rec["keys"])
    except Exception as e:                       # noqa: BLE001
        failed("ключі", e)
    try:
        config.load()
    except Exception as e:                       # noqa: BLE001 — файл зайнятий: ядро йде з тим, що має, а не падає
        failed("прочитане з config.yaml", e)
    return whole, mine


def _back(rec: dict, config, seal, log) -> tuple[bool, bool]:
    whole, mine = _undo(rec, config, seal, log)
    for pause in PAUSES:
        if whole:
            break
        time.sleep(pause)
        whole, more = _undo(rec, config, seal, log)
        mine = mine or more
    return whole, mine


def _spread(plan: dict, config, seal) -> None:
    # Порядок — від того, що ні на що не впливає, до налаштувань; пауза — раніше за самі завдання.
    for pid, inside in plan["plugins"].items():
        for name, b in inside.items():
            _write(paths.PLUGINS.joinpath(pid, *name.split("/")), b)
    _write(paths.STATE / "jobs.json", json.dumps({**_read("jobs.json", dict), **plan["held"]}, ensure_ascii=False))
    where = _files(config)
    for n, b in plan["files"].items():
        if n in plan["sealed"]:
            mac = seal.stamp(_seals()[n], plan["sealed"][n])
            if mac and n != "approval_rules.json":      # цей файл відбитка в собі не носить
                b = json.dumps({**json.loads(b), "seal": mac}, ensure_ascii=False, indent=1).encode("utf-8")
        _write(where[n], b)
    _write(config.path, yaml.safe_dump({**config.all(), **plan["config"]}, allow_unicode=True, sort_keys=False))
    config.load()


class Profile:
    """Двері для вікна."""

    def __init__(self, facade, seal, keyring_fn=_keyring):
        self.facade, self.seal, self._kr = facade, seal, keyring_fn

    def export(self, password: str, actor: str) -> dict:
        p = collect(self.facade, self._kr)
        blob, inside = lock(p, password), summary(check(p))      # чого не прийняв би імпорт, того й не зберігаємо
        self.facade.journal.add(actor, "profile.export", True, "Профіль для перенесення збережено у файл (із ключами, під паролем)")
        return {"name": time.strftime("mozok-%Y-%m-%d.mozok"), "data": base64.b64encode(blob).decode("ascii"), "summary": inside}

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

    def bring(self, data, password, actor: str, rules: bool = False) -> dict:
        """rules — людина окремо погодилась на сталі дозволи з файла: вони діють без запиту."""
        if configured(self.facade):
            raise ProfileError(BUSY)
        p = self._open(data, password)
        if rules is not True:
            p["rules"] = []
            for j in p["jobs"]:                  # «safe» — це теж дозвіл: такі завдання агент запускає й знімає з паузи без запиту
                for part in (j, j.get("native") or {}):
                    if part.get("risk") == "safe":
                        part["risk"] = "confirm"
        stage(p, self.seal, self._kr)
        self.facade.journal.add(actor, "profile.import", True, "Профіль з іншого комп'ютера прийнято: налаштування почнуть діяти після перезапуску Mozok")
        return {"summary": summary(p), "restart": True}

    def cancel(self, actor: str) -> dict:
        """Передумали до перезапуску."""
        global _cancelled
        log = logging.getLogger("aihome_cc")
        if not pending() and not any(f.exists() for f in _junk()):      # проміжне без самого імпорту — залишок першої спроби скасувати
            raise ProfileError("Перенесення, яке чекало б перезапуску, немає.")
        try:
            undo = _tries(self.seal)[1] if pending() else None      # невдала спроба могла лишити половину: спершу повертаємо, як було
            if undo:
                # Модулі вже прочитали покладене з файла: повернути його зараз — вони записали б своє поверх. Тож лише
                # позначаємо (печатки немає — не переносити), а повертає, як було, наступний старт, до модулів.
                self.seal.put_macs({SEAL: None})
                _cancelled = True
                self.facade.journal.add(actor, "profile.import", None, "Перенесення профілю скасовано: перезапуск поверне все, як було")
                return {"cancelled": True, "restart": True}
            gone = cancel(self.seal, log)
        except OSError:
            gone = False
        if not gone:
            raise ProfileError("Прийнятий профіль не прибрано: диск не відповідає. Спробуйте ще раз.")
        self.facade.journal.add(actor, "profile.import", None, "Перенесення профілю скасовано до перезапуску")
        return {"cancelled": True}

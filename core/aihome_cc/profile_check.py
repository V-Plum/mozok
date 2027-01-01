"""Перевірка вмісту чужого профілю й перелік для людини: лише відомі розділи, значення звичного виду, жодних шляхів назовні (AH-218)."""
from __future__ import annotations
import base64
import math
import re

from . import profile_roles
from .profile_file import NEWER, ProfileError, WRONG
from .profile_collect import CONFIG, ERRAND, HOME_LOGIN, MAX_PLUGINS, TELEGRAM, _PLUGIN, _accounts, _dig, _put, _rows

BAD_CONF = "У профілі є налаштування, яких Mozok не розуміє. Такий профіль не відкриваю."
_PART = re.compile(r'^[^<>:"/\\|?*\x00-\x1f]{1,120}$')
_JOB = re.compile(r"[^{}\x00-\x1f]{1,120}")
_NAME = re.compile(r"[\w\- ][\w\-. ]{0,59}")
_DEVICE = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.I)
CLASH = "Завдання «{}» має той самий id, що й копія: замість копії виконувалась би його команда. Змініть id у jobs.yaml."
BAD_JOB = "У профілі є завдання або копія, яких Mozok не розуміє. Такий профіль не відкриваю."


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
    errands = [{**{k: e[k] for k in ERRAND if k in e}, "paused": True} for e in _rows(data.get("errands")) if e.get("id") and e.get("title")]
    roles, errands = profile_roles.checked(data.get("roles"), errands)
    guarded = data.get("protected") if isinstance(data.get("protected"), dict) else {}
    return {
        "app": str(data.get("app") or "")[:40], "made": data["made"] if isinstance(data.get("made"), int) else None, "config": conf,
        "secrets": {k: v for k, v in secrets.items() if k in known and isinstance(v, str) and 0 < len(v) <= 4000},
        "secrets_file": data["secrets_file"] if isinstance(data.get("secrets_file"), str) else "",
        "jobs": jobs, "job_modes": _rows(data.get("job_modes"), str),
        "errands": errands, "roles": roles,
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


def summary(p: dict, roles_why: str = "") -> dict:
    """Що у профілі — для людини, яка вирішує, чи приймати файл: не лише назви, а й куди, якою командою, який саме дозвіл."""
    from . import backup_records as br
    from .config import DEFAULTS
    from .own_roles import role_words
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
        "errands": [_line(str(e["title"]) + (f" (роль: {profile_roles.title(e, p['roles'])})" if "role" in e else ""), e.get("prompt")) for e in p["errands"]],
        "own_roles": p["roles"], "role_words": role_words() if p["roles"] else None, "homeless": profile_roles.homeless(p["errands"], p["roles"]), "roles_why": roles_why,
        "rules": [_line(r["title"], r["key"]) for r in p["rules"]],
        "plugins": sorted(p["plugins"]), "protected": len({*p["protected"]["patterns"], *p["protected"]["legacy"]}),
        "telegram": bool(p["secrets"].get(TELEGRAM) and p["telegram"].get("chat_id")), "secrets": len(p["secrets"]) + bool(p["secrets_file"].strip()),
    }

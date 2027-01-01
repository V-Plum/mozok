"""Розкласти прийнятий профіль по файлах і сховищу паролів — і повернути, як було (AH-218). Коли саме, вирішує profile.py."""
from __future__ import annotations
import base64
import hashlib
import json
import os
import pathlib
import shutil
import yaml

from . import jobs_state, paths
from .profile_collect import SERVICE, _accounts, _dig, _read, _rows

STAGED_SECRETS, TRIED = paths.STATE / "profile_secrets.yaml", paths.STATE / "profile_import.tries"
NEW = "profile-new:"                         # ключі з файла, доки перенесення не почалось
BEFORE = "profile-before:"                   # ключі, що лежали тут до перенесення, — доки воно не завершилось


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


def _files(config) -> dict[str, pathlib.Path]:
    """Файли, які змінюються цілком. config.yaml і jobs.json — окремо: у них поруч лежить і наше, і людини."""
    names = ("errands.json", "telegram.json", "radio.json", "checks.json", "ha_protected.json", "approval_rules.json", "plugins.json", "setup.json", "agent_roles.json")
    return {"jobs": paths.JOBS, "secrets": paths.SECRETS, **{n: paths.STATE / n for n in names}}


def _seals() -> dict[str, str]:
    from .standing_rules import SEAL_RULES
    from .plugins import SEAL as PLUGINS
    from .protect import SEAL as GUARD
    from .role_store import SEAL as ROLES
    return {"agent_roles.json": ROLES, "approval_rules.json": SEAL_RULES, "plugins.json": PLUGINS, "ha_protected.json": GUARD}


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


def _plan(p: dict, config, seal) -> dict:
    """Усе, що ляже на диск, — ще до першого запису: відкат має знати наше в обличчя."""
    from . import backup_records as br, backup_verify
    from .standing_rules import Rules
    from .config import _deep_merge
    from .jobs import read_defs
    from .plugins import Plugins
    from .profile_roles import homeless, settle
    from .protect import Protect
    from .role_store import RoleStore

    def dump(v) -> bytes:
        return json.dumps(v, ensure_ascii=False, indent=1).encode("utf-8")
    files, sealed = {}, {}
    roles, used, errands, _why = settle(p.get("roles") or [], p["errands"], _peek(paths.STATE / "agent_roles.json"), seal)
    if roles:
        files["agent_roles.json"], sealed["agent_roles.json"] = dump(roles), RoleStore._payload(roles)
    if p["plugins"]:                             # довіра від колишнього плагіна з тією самою назвою
        files["plugins.json"], sealed["plugins.json"] = dump({"_v": 2, "on": {}, "trusted": []}), Plugins._payload({}, [])
    records = br.load(_dig(p["config"], "backups.records"))
    if p["jobs"]:
        files["jobs"] = yaml.safe_dump({"jobs": p["jobs"]}, allow_unicode=True, sort_keys=False).encode("utf-8")
    held = {*(br.job_id(r) for r in records), *(read_defs(yaml.safe_load(files["jobs"])["jobs"]) if p["jobs"] else ()), *([backup_verify.JOB] if records else [])}
    for name, value in (("errands.json", errands), ("telegram.json", p["telegram"]), ("radio.json", p["radio"]),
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
    return {"files": files, "sealed": sealed, "homeless": bool(homeless(errands, used)),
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
            if mac and n not in ("approval_rules.json", "agent_roles.json"):      # ці відбитка в собі не носять
                b = json.dumps({**json.loads(b), "seal": mac}, ensure_ascii=False, indent=1).encode("utf-8")
        _write(where[n], b)
    _write(config.path, yaml.safe_dump({**config.all(), **plan["config"]}, allow_unicode=True, sort_keys=False))
    config.load()

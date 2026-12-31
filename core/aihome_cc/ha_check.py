"""Перевірка чернетки автоматизації, скрипта чи сцени до запису (AH-184): будова, час, перевірка самим Home Assistant, застереження."""
from __future__ import annotations
import fnmatch
import json
import re

from .ha_base import HaToolError, _dump, _entity, _name, _no, _s
from .ha_limits import (Follow, _DATA_ROUTES, _EID, _TARGET_KEYS, _Unseen, _entity_problem, _flat, _ids, _loose, _protected, _reach, _run,
                        _service_problem, _services, _strings, scan)

MAX_CONFIG = 40_000


def _dicts(node) -> list[dict]:
    if isinstance(node, dict):
        return [node] + [x for v in node.values() for x in _dicts(v)]
    return [x for v in node for x in _dicts(v)] if isinstance(node, list) else []


def _leaves(node) -> list:
    if isinstance(node, dict):
        return [x for v in node.values() for x in _leaves(v)]
    return [x for v in node for x in _leaves(v)] if isinstance(node, list) else [node]


def _vars(node) -> list[str]:
    """Усі блоки змінних тексту — щоб помітити, що їх змінено."""
    if isinstance(node, dict):
        own = [json.dumps(v, sort_keys=True, ensure_ascii=False, default=str) for k, v in node.items() if k in ("variables", "trigger_variables", "for_each")]
        return sorted(own + [x for v in node.values() for x in _vars(v)])
    return sorted(x for v in node for x in _vars(v)) if isinstance(node, list) else []


def _bad_time(node, path: str = "") -> str | None:
    """Час без лапок у YAML стає числом секунд: 11:00:00 → 39600, і автоматизація мовчки вимикається."""
    if isinstance(node, dict):
        kind = node.get("trigger") or node.get("platform") or node.get("condition")
        if kind == "time":
            for k in ("at", "before", "after"):
                v = node.get(k)
                if any(isinstance(x, (int, float)) for x in (v if isinstance(v, list) else [v])):
                    return f"{path or 'time'}.{k}"
        node = list(node.items())
    elif isinstance(node, list):
        node = list(enumerate(node))
    else:
        return None
    for k, v in node:
        r = _bad_time(v, f"{path}.{k}".strip("."))
        if r:
            return r
    return None


def _time_ok(cfg: dict) -> None:
    where = _bad_time(cfg)
    if where:
        _no(f"{where}: час має бути рядком «11:00:00». Без лапок YAML читає його як число секунд, і автоматизація не завантажиться.")


def _ha_accepts(triggers, conditions, actions) -> None:
    cmd = {"type": "validate_config", "actions": actions}
    if triggers:
        cmd["triggers"] = triggers
    if conditions:
        cmd["conditions"] = conditions
    res = ht._ws(cmd)[0]
    if isinstance(res, dict):
        bad = [f"{k}: {v.get('error')}" for k, v in res.items() if isinstance(v, dict) and v.get("valid") is False]
        if bad:
            _no("Home Assistant не приймає цей текст. " + "; ".join(bad))


def validate(kind: str, cfg: dict) -> None:
    """Чи прийме Home Assistant текст, який повертає власник (AH-205). Меж для агентів тут немає: діє людина."""
    if kind == "scene" or "use_blueprint" in cfg:
        return
    auto = kind == "automation"
    _time_ok(cfg)
    _ha_accepts(cfg.get("triggers", cfg.get("trigger")) if auto else None, cfg.get("conditions", cfg.get("condition")) if auto else None,
                cfg.get("actions", cfg.get("action")) if auto else cfg.get("sequence"))


def _check_config(facade, kind: str, cfg: dict, old: dict | None = None) -> list[str]:
    """Перевірити текст до того, як турбувати власника. Повертає застереження для нього. old — чинний текст."""
    notes, prot = [], _protected(facade)
    try:
        if len(json.dumps(cfg, ensure_ascii=False)) > MAX_CONFIG:
            _no("Текст завеликий.")
    except (TypeError, ValueError):
        _no("Текст має складатися зі звичайних значень JSON.")
    if kind == "scene":
        if not isinstance(cfg.get("entities"), dict) or not cfg.get("name"):
            _no("Сцені потрібні name й entities.")
        follow = Follow(prot, old)
        follow.budget += len(cfg["entities"])
        for eid in cfg["entities"]:               # і всередину: скрипт чи група у складі сцени
            follow(str(eid), notes)
        return notes
    if not str(cfg.get("alias") or "").strip():
        _no("Потрібна назва: поле alias.")
    if "use_blueprint" in cfg:
        found = set(_ids(cfg["use_blueprint"]))
        for d in _dicts(cfg["use_blueprint"]):    # вхід-ціль: зона, пристрій, мітка
            if any(_flat(d.get(k)) for k in _TARGET_KEYS[1:]):
                found |= _reach(d, None)
        for v in _strings(_leaves(cfg["use_blueprint"])):
            if re.fullmatch(r"[0-9a-f]{32}", v.strip()):                      # номер сутності чи пристрою в реєстрі
                found |= {e for e, r in ht._registry().items() if r.get("reg_id") == v.strip()} | _reach({"device_id": v.strip()}, None)
        for eid in sorted(found):
            why = _entity_problem(eid, prot)
            if why:
                _no(why)
        return ["Дії задає шаблон (blueprint): тут їх не видно."]
    actions = cfg.get("actions", cfg.get("action")) if kind == "automation" else cfg.get("sequence")
    triggers = cfg.get("triggers", cfg.get("trigger")) if kind == "automation" else None
    conditions = cfg.get("conditions", cfg.get("condition")) if kind == "automation" else None
    if not actions:
        _no("Немає дій: поле " + ("actions." if kind == "automation" else "sequence."))
    if kind == "automation" and not triggers:
        _no("Немає тригерів: поле triggers.")
    _time_ok(cfg)
    follow = Follow(prot, old)
    scan(actions, prot, notes, frozenset(_services(old or {})), follow)
    if follow.tolerated and _vars(cfg) != _vars(old or {}):
        _no("У тексті є дія, ціль якої обчислює шаблон (її написала людина), а змінні змінено: не видно, чого вона тепер торкнеться. "
            "Змінні в такому тексті міняє людина в Home Assistant.")
    _ha_accepts(triggers, conditions, actions)
    known = {s["entity_id"] for s in ht._states()} | set(ht._registry())
    domains = {e.split(".")[0] for e in known}
    lost = sorted({e for part in (triggers, conditions, actions) for e in _entity_fields(part) if e.split(".")[0] in domains and e not in known})
    before = set(_entity_fields(old or {}))
    if set(lost) & before:
        notes.append("Цих сутностей уже немає, але вони були в тексті раніше: " + ", ".join(sorted(set(lost) & before)[:10]))
    lost = [e for e in lost if e not in before]
    if lost:
        _no("Таких сутностей немає: " + ", ".join(lost[:10]) + ". Знайдіть справжні id через ha_states.")
    return list(dict.fromkeys(notes))


def _entity_fields(node) -> list[str]:
    """Лише значення полів entity_id: інший текст (шаблони, назви служб) сюди не потрапляє."""
    if isinstance(node, list):
        return [e for x in node for e in _entity_fields(x)]
    if not isinstance(node, dict):
        return []
    out = []
    for k, v in node.items():
        if k == "entity_id":
            for x in v if isinstance(v, list) else str(v).split(","):
                x = str(x).strip().lower()
                if re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", x):
                    out.append(x)
        else:
            out += _entity_fields(v)
    return out


def _object_guard(facade, kind: str, cid: str | None) -> None:
    """Автоматизацію, скрипт чи сцену, яку власник закрив від агентів, не можна ні переписати, ні видалити (AH-256):
    інакше «не чіпати» обходилось би зміною її тригерів чи тіла."""
    if not cid:
        return
    prot = _protected(facade)
    if not prot:
        return
    ids = {f"{kind}.{cid}"} if kind == "script" else set()
    for s in ht._states():
        eid = s.get("entity_id") or ""
        if eid.startswith(kind + ".") and str((s.get("attributes") or {}).get("id") or "") == cid:
            ids.add(eid)
    try:                                         # перейменований скрипт, вимкнена в реєстрі автоматизація: станом їх не знайти
        reg = ht._registry()
    except HaToolError:
        raise
    except Exception:                            # noqa: BLE001 — не знаємо, чия це сутність: відмовити безпечніше
        _no("Home Assistant не відповів: не вдалося перевірити, чи власник не закрив це від агентів. Спробуйте пізніше.")
    for eid, r in reg.items():
        if eid.startswith(kind + ".") and str(r.get("unique_id") or "") == cid:
            ids.add(eid)
    for eid in sorted(ids):
        if any(fnmatch.fnmatch(eid, p) for p in prot):
            _no(f"{eid}: власник захистив це від агентів, тож і змінити чи видалити його агент не може. Це робить людина в Home Assistant.")


def _plan_call(facade, args: dict) -> tuple[dict, str, str, str, str]:
    service = _s(args, "service").lower()
    if not re.fullmatch(r"[a-z_0-9]+\.[a-z0-9_]+", service):
        _no("Параметр «service»: домен.служба, наприклад light.turn_on.")
    why = _service_problem(service)
    if why:
        _no(why)
    data = args.get("data") or {}
    if not isinstance(data, dict):
        _no("Параметр «data»: потрібен об'єкт.")
    if {"entity_id", "area_id", "device_id", "label_id", "floor_id"} & set(data):
        _no("Цілі вказують лише в entities, поіменно.")
    if len(json.dumps(data, ensure_ascii=False)) > 4000:
        _no("Параметр «data» завеликий.")
    ids = [_entity(e) for e in _s(args, "entities", True, 2000).split(",") if e.strip()]
    domain = service.split(".")[0]
    if not ids and domain not in ("notify", "persistent_notification", "tts", "script"):
        _no("Вкажіть entities: сутності, на які діє служба.")
    if len(ids) > 25:
        _no("Забагато сутностей за раз: до 25.")
    names, prot = {s["entity_id"]: _name(s) for s in ht._states()}, _protected(facade)
    for eid in ids:
        why = _entity_problem(eid, prot)
        if why:
            _no(why)
        if eid not in names:
            _no(f"Сутності {eid} немає. Пошук — ha_states.")
        if domain != "homeassistant" and domain not in ("notify", "tts") and eid.split(".")[0] != domain:
            _no(f"{service} не діє на {eid}: домени різні.")
    notes: list[str] = []
    follow = Follow(prot)
    try:
        for eid in ids:
            follow(eid, notes, run=_run(service, eid))
        if domain == "script" and service not in ("script.turn_on", "script.turn_off", "script.toggle", "script.reload"):
            if service not in names:
                _no(f"Скрипту {service} немає. Перелік — ha_configs.")
            follow(service, notes)                                            # script.назва — і служба, і сутність
    except _Unseen as e:
        _no(str(e))
    if domain in _DATA_ROUTES:                                                # і змінні скрипта: сутність у них може стати ціллю
        _loose(data, prot)
    if domain in ("button", "input_button"):
        notes.append("Що саме робить кнопка, з назви не видно.")
    note = "".join(f"⚠ {n}\n" for n in dict.fromkeys(notes))
    summary = note + service + (("\n" + "\n".join(f"{names[e]} ({e})" for e in ids)) if ids else "") + ("\n\n" + _dump(data) if data else "")
    return {"service": service, "entities": ids, "data": data}, "confirm", "Виконати в Home Assistant", ", ".join(names[e] for e in ids[:4]) or service, summary


def call_problem(facade, service: str, ids: list[str], data: dict) -> str | None:
    """Чи не зачепить виклик служби те, що закрито від агентів, — напряму або всередині скрипта, сцени, групи,
    автоматизації. Для дій, які описано не тут (плагіни): перевіряється в момент виклику, бо список міняється."""
    service = str(service).strip().lower()
    ids = [str(e).strip().lower() for e in ids]
    odd = next((e for e in ids if not _EID.fullmatch(e)), None)
    if odd is not None:                          # «all», номер у реєстрі, шаблон: не видно, чого торкнеться
        return f"«{odd[:40]}»: дія має називати сутності поіменно."
    prot = _protected(facade)
    try:
        follow, notes = Follow(prot), []
        follow.budget += len(ids)
        for eid in ids:
            follow(eid, notes, run=_run(service, eid))
        if service.split(".")[0] == "script" and service not in ("script.turn_on", "script.turn_off", "script.toggle", "script.reload"):
            follow(service, notes)
        if service.split(".")[0] in _DATA_ROUTES:
            _loose({k: v for k, v in (data or {}).items() if k not in _TARGET_KEYS}, prot)
    except HaToolError as e:
        return str(e)
    except Exception as e:                       # noqa: BLE001 — Home Assistant не відповів: не знаємо, отже ні
        return f"Home Assistant не відповів, тож не видно, чи дія не зачепить закрите від агентів: {e!r}"[:300]
    return None


# Наприкінці, бо ha_tools сам імпортує цей модуль; потрібне лише під час викликів. Імпортувати цей модуль — через ha_tools.
from . import ha_tools as ht  # noqa: E402

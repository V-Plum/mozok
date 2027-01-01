"""Home Assistant для агентів (AH-184): стани, історія, автоматизації — інструменти MCP `mozok_ha_*`.

Токен Home Assistant агентам не дається: вони бачать дім лише крізь ці інструменти.
Читання виконується одразу. Кожен запис (автоматизація, скрипт, сцена, виклик служби) — запит власнику, у якому видно
повний текст зміни. Перед записом стара версія лягає у `state\\ha_backups`; якщо Home Assistant її не завантажив,
Mozok повертає попередню.

Межі тримає ядро, а не текст скіла: замки, ворота, клапани, сигналізацію й сирени звідси не рухають узагалі —
ні викликом служби, ні через автоматизацію; те саме для сутностей, які власник відмітив у вікні Mozok
(«Що небезпечно вмикати», protect.py): їх не чіпають, а відмічені автоматизації, скрипти й сцени не переписують.
"""
from __future__ import annotations
import datetime
import difflib
import json
import time
import urllib.error
import urllib.parse

from . import approval_params, ha_replay, paths
from .home import HomeError, link
from .ha_base import HaToolError, KINDS, NotLoaded, Refused, Stale, Unsure, _cid, _dump, _hash, _kind, _name, _no, _slug, _title
from .ha_check import _check_config, _entity_fields, _object_guard, _plan_call, call_problem, validate
from .ha_limits import FORBIDDEN, _entity_problem, _protected, scan
from .ha_look import mcp_read

BACKUPS = paths.STATE / "ha_backups"
KEEP_BACKUPS = 20

MCP_TOOLS: dict[str, dict] = {
    "ha_states": {"read": True, "description": "Сутності Home Assistant: id, назва, стан, зона, коли змінилась. Фільтри: search (частини назви чи id), "
                                               "domain (light, sensor…), area, state. Без фільтрів — лічильники за доменами й зонами.",
                  "params": {"search": "string?", "domain": "string?", "area": "string?", "state": "string?", "limit": "integer?"}},
    "ha_entity": {"read": True, "description": "Одна сутність повністю: стан, атрибути, пристрій, зона, інтеграція й автоматизації та скрипти, де вона використана.",
                  "params": {"entity": "string"}},
    "ha_history": {"read": True, "description": "Зміни стану сутності за останні hours годин (типово 24, до 240): перелік змін, для чисел — мінімум, максимум, середнє.",
                   "params": {"entity": "string", "hours": "number?"}},
    "ha_template": {"read": True, "description": "Обчислити шаблон Jinja на живому Home Assistant. Нічого не змінює; так перевіряють умови до запису автоматизації.",
                    "params": {"template": "string"}},
    "ha_services": {"read": True, "description": "Служби домену з полями, які вони приймають, і чи можна викликати їх через ha_call.",
                    "params": {"domain": "string"}},
    "ha_configs": {"read": True, "description": "Автоматизації, скрипти або сцени (kind = automation|script|scene): id для ha_config_get, назва, чи увімкнено, "
                                                "останній запуск. problem — не завантажилась. Описане в YAML-пакетах тут видно, але ha_config_get його не віддасть: звідси не змінюється.",
                   "params": {"kind": "string", "search": "string?"}},
    "ha_config_get": {"read": True, "description": "Повний текст автоматизації, скрипта чи сцени. backups — попередні версії, збережені Mozok; version — показати одну з них.",
                      "params": {"kind": "string", "id": "string", "version": "string?"}},
    "ha_trace": {"read": True, "description": "Останні прогони автоматизації чи скрипта: коли, чим запущено, де зупинився, помилка. run_id — кроки одного прогону.",
                 "params": {"kind": "string", "id": "string", "run_id": "string?"}},
    "ha_log": {"read": True, "description": "Помилки й попередження з журналу Home Assistant, найновіші першими; search — фільтр за текстом чи інтеграцією.",
               "params": {"search": "string?", "limit": "integer?"}},
    "ha_config_check": {"read": True, "description": "Перевірити чернетку автоматизації, скрипта чи сцени, нічого не записуючи й не турбуючи власника: межі Mozok, "
                                                     "перевірка Home Assistant, застереження, зміни відносно чинного тексту і скільки разів тригери спрацювали б за останні 3 доби. "
                                                     "Параметри — як у ha_config_save.",
                        "params": {"kind": "string", "config": "object", "id": "string?"}},
    "ha_devices": {"read": True, "description": "Здоров'я пристроїв: батарейки (рівень, через скільки днів сяде, тип; charge — вбудований акумулятор, його заряджають, і replaced — коли заряджено), що купити цього місяця, пристрої, що давно мовчать, "
                                                "слабкі ланки Zigbee. days порожнє — розряд непомітний, прогнозу немає.", "params": {}},
    "ha_changes": {"read": True, "description": "Журнал змін автоматизацій, скриптів і сцен: коли, що, хто (порожньо — поза Mozok). id — одна зміна з рядками «−/+». "
                                                "Повертає попередній текст лише власник у вікні.",
                   "params": {"search": "string?", "id": "string?"}},
    "ha_config_save": {"description": "Створити або змінити автоматизацію, скрипт чи сцену. config — повний текст об'єктом (alias, triggers, conditions, actions, mode). "
                                      "Без id створюється нова. Mozok перевіряє текст, показує власнику зміни, зберігає стару версію, записує й перевіряє, що "
                                      "завантажилось; якщо ні — повертає попередню.",
                       "params": {"kind": "string", "config": "object", "id": "string?"}},
    "ha_config_delete": {"description": "Видалити автоматизацію, скрипт чи сцену. Копія лишається в Mozok.", "params": {"kind": "string", "id": "string"}},
    "ha_call": {"description": "Викликати службу Home Assistant для названих сутностей (service = light.turn_on, entities через кому, data — поля служби).",
                "params": {"service": "string", "entities": "string?", "data": "object?"}},
}


def _api(method: str, path: str, body=None, timeout: float = 20):
    try:
        return link.request(method, path, body, timeout)
    except HomeError as e:
        raise HaToolError(str(e)) from None
    except urllib.error.HTTPError as e:
        try:
            text = str(json.loads(e.read()).get("message") or "")
        except Exception:                   # noqa: BLE001
            text = ""
        if e.code in (401, 403):
            _no("Home Assistant відмовив: токен Mozok не має прав адміністратора.")
        if e.code == 404:
            _no("Home Assistant такого не знає." + (f" {text}" if text else ""))
        _no(f"Home Assistant відхилив запит (код {e.code})." + (f" {text}" if text else ""))
    except HaToolError:
        raise
    except Exception:                       # noqa: BLE001
        _no("Home Assistant не відповідає.")


def _ws(*commands: dict) -> list:
    try:
        return link.ws(*commands)
    except HomeError as e:
        raise HaToolError(str(e)) from None
    except Exception:                       # noqa: BLE001
        _no("Home Assistant не відповідає.")


# ---- реєстри: зони й пристрої ----
_REG: tuple[float, dict] | None = None
_SCOPE: tuple[dict, dict] = ({}, {})          # (зони: id → поверх і мітки, пристрої: id → зона й мітки) — разом із _REG


def _registry() -> dict:
    global _REG, _SCOPE
    if _REG and time.time() - _REG[0] < 60:
        return _REG[1]
    areas, devices, entities = _ws({"type": "config/area_registry/list"}, {"type": "config/device_registry/list"},
                                   {"type": "config/entity_registry/list"})
    names = {a["area_id"]: a["name"] for a in areas or []}
    devs = {d["id"]: d for d in devices or []}
    out = {}
    for e in entities or []:
        d = devs.get(e.get("device_id")) or {}
        out[e["entity_id"]] = {"area": names.get(e.get("area_id") or d.get("area_id")) or "", "platform": e.get("platform") or "", "category": e.get("entity_category"),
                               "device": d.get("name_by_user") or d.get("name") or "", "model": d.get("model") or "",
                               "manufacturer": d.get("manufacturer") or "", "unique_id": e.get("unique_id"), "disabled": bool(e.get("disabled_by")), "reg_id": e.get("id"),
                               "device_id": e.get("device_id"), "area_id": e.get("area_id"), "labels": list(e.get("labels") or [])}
    _SCOPE = ({a["area_id"]: {"floor": a.get("floor_id"), "labels": set(a.get("labels") or [])} for a in areas or []},
              {i: {"area": d.get("area_id"), "labels": set(d.get("labels") or [])} for i, d in devs.items()})
    _REG = (time.time(), out)
    return out


def _states() -> list[dict]:
    rows = _api("GET", "/api/states", timeout=30)
    return rows if isinstance(rows, list) else []


# ---- читання ----


def _config(kind: str, cid: str) -> dict | None:
    try:
        return link.request("GET", f"/api/config/{kind}/config/{urllib.parse.quote(cid, safe='')}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        if e.code in (401, 403):
            raise Refused("Home Assistant відмовив: токен Mozok не має прав адміністратора.")
        raise Refused(f"Home Assistant відхилив запит (код {e.code}).") from None
    except HomeError as e:
        raise HaToolError(str(e)) from None
    except Exception:                       # noqa: BLE001
        _no("Home Assistant не відповідає.")


def _backup_dir(kind: str, cid: str):
    return BACKUPS / kind / cid


def _backups(kind: str, cid: str) -> list[str]:
    d = _backup_dir(kind, cid)
    return sorted((p.stem for p in d.glob("*.json")), reverse=True) if d.is_dir() else []


def _span(days: float) -> str:
    return f"{days:g} доби" if days >= 2 else f"{max(1, round(days * 24))} год"


def _fires(cfg: dict) -> str:
    """Рядок для запиту: скільки разів тригери спрацювали б. Не порахувалось — порожньо: зміні це не заважає."""
    try:
        r = ha_replay.replay(link.request, cfg.get("triggers", cfg.get("trigger")), time.time())
    except Exception:                            # noqa: BLE001
        return ""
    if not r["counted"]:
        return ""
    text = f"За останні {_span(r['days'])} тригери спрацювали б разів: {r['times']} (умови не враховано)"
    if r["last"]:
        text += "; востаннє " + ", ".join(time.strftime("%d.%m %H:%M", time.localtime(t)) for t in r["last"][-3:])
    return text + "." + (f" Не пораховано: {', '.join(r['skipped'])}." if r["skipped"] else "")


# ---- план: що саме побачить власник ----


def mcp_plan(facade, tool: str, args: dict) -> tuple[dict, str, str, str, str]:
    """(чисті параметри, risk, назва, ціль, пояснення) — у тому вигляді, як їх чекає шлюз агентів."""
    if tool == "ha_call":
        return _plan_call(facade, args)
    kind, cid = _kind(args), _cid(args, optional=tool == "ha_config_save")
    _object_guard(facade, kind, cid)
    old = _config(kind, cid) if cid else None
    if tool == "ha_config_delete":
        if old is None:
            _no("Такого id немає або це описано в YAML. Перелік — ha_configs.")
        return ({"kind": kind, "id": cid, "base": _hash(old)}, "confirm", f"Видалити: {KINDS[kind]}", _title(old),
                "Копія лишиться в Mozok, її можна буде повернути.\n\n" + _dump(old))
    cfg = args.get("config")
    if not isinstance(cfg, dict) or not cfg:
        _no("Параметр «config»: потрібен об'єкт із повним текстом.")
    if cid and old is None and cid not in _deleted(kind):
        _no("Такого id немає або це описано в YAML. Перелік — ha_configs; щоб створити нову, не вказуйте id.")
    cfg = {k: v for k, v in cfg.items() if k != "id"}
    notes = _check_config(facade, kind, cfg, old)
    if not cid:
        cid = _slug(_title(cfg)) if kind == "script" else str(int(_hash(cfg), 16))[:13]      # той самий текст — той самий запит
        _object_guard(facade, kind, cid)                 # новий скрипт не може зайняти назву, закриту шаблоном
        if kind != "script" and _config(kind, cid) is not None:
            cid = str(int(time.time() * 1000))
        if kind == "script" and _config(kind, cid) is not None:
            _no(f"Скрипт «{cid}» уже є. Щоб змінити його, вкажіть id.")
    was = {k: v for k, v in (old or {}).items() if k != "id"} if old else None
    if was == cfg:
        _no("Змін немає: такий текст уже збережено.")
    warn = "".join(f"⚠ {n}\n" for n in notes)
    if was is None:
        body = _dump(cfg)
    else:
        diff = list(difflib.unified_diff(_dump(was).splitlines(), _dump(cfg).splitlines(), lineterm="", n=2))[2:]
        body = "\n".join(x for x in diff if not x.startswith("@@"))
    same = was is not None and was.get("triggers", was.get("trigger")) == cfg.get("triggers", cfg.get("trigger"))
    fires = "" if kind != "automation" or same or "use_blueprint" in cfg else _fires(cfg)
    if fires:
        warn += f"ⓘ {fires}\n"
    return ({"kind": kind, "id": cid, "config": cfg, "base": _hash(old)}, "confirm",
            f"{'Змінити' if was is not None else 'Створити'}: {KINDS[kind]}", _title(cfg), (warn + "\n" if warn else "") + body)


def _deleted(kind: str) -> set[str]:
    d = BACKUPS / kind
    return {p.name for p in d.iterdir()} if d.is_dir() else set()


def mcp_rule(tool: str, clean: dict, title: str, target: str) -> dict | None:
    """Сталий дозвіл — лише для буденного: та сама служба на ті самі світло, медіа чи клімат. Тексти автоматизацій — щоразу."""
    if tool == "ha_call" and clean["entities"] and all(e.split(".")[0] in ("light", "media_player", "fan", "climate", "input_boolean") for e in clean["entities"]):
        # З рівно тими самими даними (AH-340): «яскравість 10» не дозволяє «яскравість 100», а дозвіл без даних — виклику з даними.
        return approval_params.rule(f"ha_call:{clean['service']}:{','.join(sorted(clean['entities']))}", clean["data"], clean["service"], target)
    return None


# ---- запис ----
def _save_backup(kind: str, cid: str, cfg: dict) -> str:
    d = _backup_dir(kind, cid)
    d.mkdir(parents=True, exist_ok=True)
    ver = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    (d / f"{ver}.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    for old in _backups(kind, cid)[KEEP_BACKUPS:]:
        (d / f"{old}.json").unlink(missing_ok=True)
    return ver


def _running(kind: str, eid: str) -> str | None:
    """Відбиток тексту, з яким автоматизація чи скрипт зараз працює; для сцен і мовчання — None."""
    if kind == "scene":
        return None
    r = _ws({"type": f"{kind}/config", "entity_id": eid})[0]
    cfg = r.get("config") if isinstance(r, dict) else None
    return _hash({k: v for k, v in cfg.items() if k != "id"}) if isinstance(cfg, dict) else None


def _entity_of(kind: str, cid: str) -> tuple[str, bool]:
    """(сутність, чи вимкнена в реєстрі) за id; скрипт могли перейменувати, тож спершу реєстр."""
    for eid, r in _registry().items():
        if eid.startswith(kind + ".") and str(r.get("unique_id") or "") == cid:
            return eid, bool(r.get("disabled"))
    return (f"script.{cid}" if kind == "script" else ""), False


def _loaded(kind: str, cid: str, wait: float, want: dict, was: str | None, sleep=time.sleep) -> str | None:
    """Чи Home Assistant працює вже з новим текстом: id сутності або None; досі зі старим, хоч сутність здорова, — Unsure. Він відповідає на запис раніше, ніж перечитає
    файл, тож сама наявність сутності нічого не доводить: чекаємо на новий текст (was — відбиток того, що діяв до запису)."""
    # Нової чи зламаної до того сутності немає й доти, доки Home Assistant перечитує файл: від хиби це не відрізнити, тож ждемо вдвічі довше.
    end, named = time.time() + wait * (2 if was is None else 1), _entity_of(kind, cid)
    if named[1]:                                 # вимкнена в реєстрі: не завантажується зовсім, перевіряти нічого
        return named[0]
    bad, end2 = 0, end + wait                    # здорова сутність зі старим текстом — радше довге перечитування, ніж хиба: чекаємо вдвічі довше
    while True:
        stale = None                             # важить лише останній погляд: до перечитування стара сутність завжди здорова
        for s in _states():
            eid = s["entity_id"]
            if not eid.startswith(kind + ".") or s["state"] == "unavailable" or str((s.get("attributes") or {}).get("id") or "") != cid and eid != named[0]:
                continue
            now = _running(kind, eid)
            if now is None or was is None or now != was or now == _hash({k: v for k, v in want.items() if k != "id"}):
                return eid
            stale = eid
        bad = 0 if stale else bad + 1            # двічі поспіль: під час самого перечитування сутність на мить зникає
        if time.time() >= end and (bad >= 2 or stale and "use_blueprint" in want):
            return stale                         # blueprint: видно лише розгорнутий текст, і не кожна зміна в ньому помітна
        if stale and time.time() >= end2:
            raise Unsure("Текст записано, але Home Assistant досі працює зі старим: можливо, він ще перечитує файл.")
        sleep(1)


def _path(kind: str, cid: str) -> str:
    return f"/api/config/{kind}/config/{urllib.parse.quote(cid, safe='')}"


def _same(kind: str, cid: str, old: dict | None) -> None:
    """Перед самим записом: чи текст досі той, з яким порівнювали. Запис чекає своєї черги, і за цей час його могли змінити."""
    if _hash(_config(kind, cid)) != _hash(old) and _hash(_bare(_config(kind, cid))) != _hash(_bare(old)):
        raise Stale("Поки запит чекав, текст змінили. Прочитайте його знову й повторіть зміну.")


def _bare(cfg: dict | None) -> dict | None:
    return None if cfg is None else {k: v for k, v in cfg.items() if k != "id"}


def put(kind: str, cid: str, cfg: dict, old: dict | None, wait: float = 12) -> str:
    """Записати текст: копія старого, запис, перевірка, що діє вже новий; ні — повернути, як було, і NotLoaded.
    Коли Home Assistant замовк посередині, так і каже (Unsure): чи записалось, невідомо."""
    ver = _save_backup(kind, cid, old) if old is not None else ""
    kept = f" Попередній текст збережено: версія {ver}." if ver else ""
    eid = _entity_of(kind, cid)[0] or next((s["entity_id"] for s in _states() if s["entity_id"].startswith(kind + ".") and str((s.get("attributes") or {}).get("id") or "") == cid), "")
    was = _running(kind, eid) if eid and old is not None else None
    _same(kind, cid, old)                        # останнє перед записом: усе повільне вже позаду
    try:
        _api("POST", _path(kind, cid), _bare(cfg))
    except HaToolError as e:
        try:
            now = _config(kind, cid)
        except HaToolError:
            raise Unsure("Home Assistant замовк під час запису: чи змінився текст, невідомо." + kept) from None
        if _hash(_bare(now)) != _hash(_bare(cfg)):
            raise e
    try:
        eid = _loaded(kind, cid, wait, cfg, was)
    except Unsure as e:
        raise Unsure(str(e) + kept) from None
    except HaToolError:
        raise Unsure("Текст записано, але Home Assistant замовк: чи він завантажився, невідомо." + kept) from None
    if eid is None:
        try:
            _api("POST", _path(kind, cid), _bare(old)) if old is not None else _api("DELETE", _path(kind, cid))
        except HaToolError as e:
            raise Unsure(f"Home Assistant не завантажив новий текст, і повернути попередній не вдалося. Зараз там новий.{kept} Причина: {e}") from None
        raise NotLoaded("Home Assistant записав текст, але не завантажив його. Попередній стан повернуто. Причина — у ha_log.")
    return eid


def remove(kind: str, cid: str, old: dict) -> str:
    """Видалити, лишивши копію; повертає її версію."""
    ver = _save_backup(kind, cid, old)
    _same(kind, cid, old)
    try:
        _api("DELETE", _path(kind, cid))
    except HaToolError as e:
        try:
            left = _config(kind, cid)
        except HaToolError:
            raise Unsure(f"Home Assistant замовк під час видалення: чи видалено, невідомо. Текст збережено: версія {ver}.") from None
        if left is not None:
            raise e
    return ver


def _signed(facade, kind: str, cid: str, actor: str, old: dict | None, new: dict | None, fn):
    """Запис із підписом у журналі змін Home Assistant (AH-205); без журналу — просто запис."""
    log = getattr(facade, "ha_changes", None)
    return log.write(kind, cid, actor, old, new, fn) if log is not None else fn()


def mcp_execute(facade, tool: str, args: dict, actor: str, wait: float = 12) -> str:
    if tool == "ha_call":
        clean = _plan_call(facade, {"service": args["service"], "entities": ",".join(args["entities"]), "data": args["data"]})[0]
        d, name = clean["service"].split(".")
        _api("POST", f"/api/services/{d}/{name}", {**clean["data"], **({"entity_id": clean["entities"]} if clean["entities"] else {})}, 30)
        time.sleep(1)
        now = {s["entity_id"]: s["state"] for s in _states()} if clean["entities"] else {}
        text = f"Виконано {clean['service']}." + (" Стан зараз: " + ", ".join(f"{e} = {now.get(e, '?')}" for e in clean["entities"]) if now else "")
        facade.journal.add(actor, "ha.call", True, text)
        return text
    kind, cid = args["kind"], args["id"]
    _object_guard(facade, kind, cid)             # ще раз: власник міг закрити це, поки запит чекав
    old = _config(kind, cid)
    if _hash(old) != args["base"]:
        _no("Поки запит чекав, текст змінили. Прочитайте його знову й повторіть зміну.")
    if tool == "ha_config_delete":
        ver = _signed(facade, kind, cid, actor, old, None, lambda: remove(kind, cid, old))
        text = f"Видалено: {KINDS[kind]} «{_title(old)}». Копія — версія {ver}."
        facade.journal.add(actor, "ha.config.delete", True, text, {"kind": kind, "id": cid})
        return text
    cfg = args["config"]
    _check_config(facade, kind, cfg, old)        # межі й перевірка ще раз: за цей час могли змінитись і вони
    off = False
    if old is not None:
        off = any(s["state"] == "off" and str((s.get("attributes") or {}).get("id") or "") == cid for s in _states())
    try:
        eid = _signed(facade, kind, cid, actor, old, cfg, lambda: put(kind, cid, cfg, old, wait))
    except Unsure as e:
        facade.journal.add(actor, "ha.config.save", False, f"{KINDS[kind]} «{_title(cfg)}»: {e}", {"kind": kind, "id": cid})
        raise
    except NotLoaded:
        facade.journal.add(actor, "ha.config.save", False, f"{KINDS[kind]} «{_title(cfg)}» не завантажилась; попередній стан повернуто", {"kind": kind, "id": cid})
        raise
    idle = _entity_of(kind, cid)[1]             # вимкнена в реєстрі: Home Assistant її не завантажує зовсім
    text = f"Збережено{'' if idle else ' й завантажено'}: {KINDS[kind]} «{_title(cfg)}» ({eid}, id {cid})." + (" У Home Assistant її вимкнено, тож вона не працює." if idle else " Вона вимкнена, як і була." if off else "")
    facade.journal.add(actor, "ha.config.save", True, text, {"kind": kind, "id": cid})
    return text

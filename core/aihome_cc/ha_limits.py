"""Межі агентів у Home Assistant (AH-184): що їм недоступне назавжди і як це видно крізь скрипти, сцени, групи й шаблони.

Межі тримає ядро, а не текст скіла. Дані дому беруться через ha_tools."""
from __future__ import annotations
import fnmatch
import json
import re

from .ha_base import HaToolError, _no

# Фізично небезпечне: агент не керує цим ніколи, навіть зі схваленням.
FORBIDDEN = frozenset(("lock", "alarm_control_panel", "valve", "cover", "siren", "lawn_mower"))
# Служби, які дозволено викликати (зі схваленням). Решта — система, консоль, сирий MQTT — агентам недоступна.
CALLABLE = frozenset(("light", "switch", "fan", "climate", "humidifier", "media_player", "scene", "script", "automation", "input_boolean",
                      "input_number", "input_select", "input_text", "input_datetime", "input_button", "number", "select", "button", "text",
                      "notify", "tts", "vacuum", "timer", "counter", "todo", "persistent_notification", "homeassistant", "remote", "water_heater"))
HA_SERVICES = frozenset(("turn_on", "turn_off", "toggle", "update_entity"))   # з домену homeassistant — лише ці
# Те саме в тілі автоматизації: ці служби обходять перевірку цілі або чіпають саму систему.
# Домени поза CALLABLE, служби яких агент може додати в тіло автоматизації: цілей-сутностей у них немає або вони нешкідливі.
BODY_EXTRA = frozenset(("logbook", "system_log", "telegram_bot", "datetime", "date", "time", "adaptive_lighting", "wled"))
READ_SERVICES = frozenset(("weather.get_forecasts", "calendar.get_events", "todo.get_items"))     # лише читають, відповідь — у змінну
_TEXT_ONLY = frozenset(("notify", "tts", "persistent_notification", "logbook", "system_log", "telegram_bot"))
BAD_SERVICES = ("shell_command.*", "python_script.*", "pyscript.*", "rest_command.*", "hassio.*", "mqtt.publish", "homeassistant.stop",
                "homeassistant.restart", "recorder.purge*", "recorder.disable", "backup.*", "zha.*", "zwave_js.*", "command_line.*")
_TARGET_KEYS = ("entity_id", "area_id", "device_id", "label_id", "floor_id")
_DATA_ROUTES = frozenset(("script", "scene", "automation", "group"))      # служби, де сутність у data може стати ціллю
_TPL = re.compile(r"\{[{%]")
_EID = re.compile(r"[a-z_]+\.[a-z0-9_]+")


def _protected(facade) -> list[str]:
    """Що власник закрив від агентів: список із вікна Mozok (protect.py); записи `ha.protected` з config.yaml туди перенесено."""
    store = getattr(facade, "protect", None)
    if store is not None:
        return store.patterns()
    try:
        return [str(x).lower() for x in facade.config.get("ha.protected", []) or []]
    except Exception:                       # noqa: BLE001
        return []


def _entity_problem(eid: str, protected: list[str]) -> str | None:
    if eid.split(".")[0] in FORBIDDEN:
        return f"{eid}: замки, ворота, клапани, сигналізація й сирени агентам недоступні. Це робить людина в Home Assistant."
    if any(fnmatch.fnmatch(eid, p) for p in protected):
        return f"{eid}: цю сутність власник захистив від агентів."
    return None


def _service_problem(service: str) -> str | None:
    d, _, name = service.partition(".")
    if d in FORBIDDEN:
        return f"{service}: замки, ворота, клапани, сигналізація й сирени агентам недоступні. Це робить людина в Home Assistant."
    if d not in CALLABLE or (d == "homeassistant" and name not in HA_SERVICES):
        return f"{service}: ця служба агентам недоступна."
    return None


def _ids(v) -> list[str]:
    """Усе, що в тексті схоже на id сутності: рядок, список, через кому, усередині шаблону."""
    if isinstance(v, str):
        return re.findall(r"\b([a-z_]+\.[a-z0-9_]+)\b", v.lower())
    if isinstance(v, list):
        return [i for x in v for i in _ids(x)]
    if isinstance(v, dict):
        return [i for x in v.values() for i in _ids(x)]
    return []


def _flat(v) -> list[str]:
    """Значення цілі списком рядків: HA приймає і рядок, і список, і перелік через кому."""
    if isinstance(v, (list, tuple)):
        return [x for i in v for x in _flat(i)]
    return [x.strip() for x in v.split(",") if x.strip()] if isinstance(v, str) else []


def _strings(v) -> list[str]:
    if isinstance(v, (list, tuple)):
        return [x for i in v for x in _strings(i)]
    return [v] if isinstance(v, str) else []


def _reach(tgt: dict, domain: str | None) -> set[str]:
    """Сутності домену (None — будь-якого), до яких дійде служба з ціллю за зоною, поверхом, міткою чи пристроєм. Розв'язує так, як
    Home Assistant, але не вужче: зайва сутність у переліку — зайва перевірка, пропущена — відчинені ворота."""
    reg = ht._registry()
    areas, devs = ht._SCOPE
    labels, floors = set(_flat(tgt.get("label_id"))), set(_flat(tgt.get("floor_id")))
    a = set(_flat(tgt.get("area_id"))) | {i for i, x in areas.items() if x["floor"] in floors or x["labels"] & labels}
    d = set(_flat(tgt.get("device_id"))) | {i for i, x in devs.items() if x["area"] in a or x["labels"] & labels}
    return {eid for eid, r in reg.items() if (domain is None or eid.split(".")[0] == domain)
            and (r.get("device_id") in d or r.get("area_id") in a or labels & set(r.get("labels") or ()))}


def _nodes(node) -> list[str]:
    """Кожен вузол тексту рядком — щоб упізнати дію, яку людина написала раніше й агент не міняв."""
    if isinstance(node, dict):
        return [json.dumps(node, sort_keys=True, ensure_ascii=False, default=str)] + [x for v in node.values() for x in _nodes(v)]
    if isinstance(node, list):
        return [x for v in node for x in _nodes(v)]
    return []


def _run(service: str, eid: str = ""):
    """Як служба чіпає автоматизацію: запускає (True), вмикає («enable») чи ні те, ні те."""
    if service == "automation.trigger":
        return True
    general = service in ("homeassistant.turn_on", "homeassistant.toggle") and str(eid).strip().lower().startswith("automation.")
    return "enable" if general or service in ("automation.turn_on", "automation.toggle") else False


class _Unseen(HaToolError):
    """Не небезпечне напевно, а невидиме: що саме зачепить дія, з тексту не видно."""


class Follow:
    """Пройти всередину викликаного: скрипт, сцена, група чи запущена автоматизація можуть відчинити замок, хоча
    назва служби невинна. Небезпечне → HaToolError; чого не видно — теж, крім того, що вже стояло в чинному тексті."""

    def __init__(self, protected: list[str], old=None):
        self.protected, self.seen, self._rows = protected, set(), None
        self.old = set(_ids(old)) if old else set()
        self.old_nodes = set(_nodes(old)) if old else set()
        self.budget, self.bad, self.tolerated = 60, {}, False     # tolerated — у тексті лишилась невидима дія, яку писала людина

    def was(self, node) -> bool:
        """Саме така дія вже стояла в чинному тексті."""
        return isinstance(node, dict) and _nodes(node)[0] in self.old_nodes

    def could(self, domain: str) -> bool:
        """Чи є серед закритого власником щось із цього домену."""
        if any("." in p and p.split(".")[0] == domain for p in self.protected):
            return True                           # запис може стосуватись і сутності, якої ще немає
        return any(e.split(".")[0] == domain and _entity_problem(e, self.protected) for e in self.rows())

    def rows(self) -> dict:
        if self._rows is None:
            self._rows = {s["entity_id"]: s for s in ht._states()}
        return self._rows

    def _blind(self, eid: str, notes: list[str], why: str) -> None:
        if eid not in self.old:
            _no(f"{eid}: {why}, тож не видно, чи не торкнеться замків або воріт. Це робить людина в Home Assistant.")
        notes.append(f"{eid}: {why}; у тексті це було раніше.")

    def __call__(self, eid: str, notes: list[str], run=False) -> None:
        key = (str(eid).strip().lower(), run)
        if key in self.bad:                       # удруге всередину не йдемо, але й «невидиме» не забуваємо
            raise _Unseen(self.bad[key])
        try:
            self._walk(eid, notes, run)
        except _Unseen as e:
            self.bad[key] = str(e)
            raise

    def _walk(self, eid: str, notes: list[str], run=False) -> None:
        """run: True — автоматизацію запускають; "enable" — вмикають (її дії перевіряються так само, але чого не
        видно — YAML, blueprint — лише застереження: вмикати власні автоматизації людини агентові можна)."""
        blind = self._blind if run != "enable" else (lambda e, n, why: n.append(f"{e}: {why}, тож не видно, що вона робитиме, коли її ввімкнуть."))
        eid = eid.strip().lower()
        why = _entity_problem(eid, self.protected)
        if why:
            _no(why)
        if (eid, run) in self.seen:
            return
        self.seen.add((eid, run))
        if len(self.seen) > self.budget:
            _no("Забагато вкладених викликів.")
        kind = eid.split(".")[0]
        s = self.rows().get(eid)
        members = ((s or {}).get("attributes") or {}).get("entity_id")
        if isinstance(members, (list, tuple)):                                  # група або сцена: усі її сутності
            self.budget += len(members)                                         # ширина — не глибина
            for m in members:
                self._member(eid, str(m), notes)
        elif kind == "scene" and s:
            self._blind(eid, notes, "склад цієї сцени Home Assistant не показує")
        if kind == "script" or (kind == "automation" and run):
            if not s:
                return                                                          # немає такої: скаже перевірка сутностей
            reg = (ht._registry().get(eid) or {}).get("unique_id")
            cid = str((s["attributes"].get("id") if kind == "automation" else None) or reg or eid.split(".")[1])
            cfg = ht._config(kind, cid)
            if cfg is None:
                blind(eid, notes, "описано в YAML")
            elif "use_blueprint" in cfg:
                blind(eid, notes, "дії задає шаблон (blueprint)")
            else:
                try:
                    scan(cfg.get("actions", cfg.get("action", cfg.get("sequence"))), self.protected, notes, frozenset(_services(cfg)), self)
                except _Unseen as e:              # вирішить той, хто викликає: чи стояла ця дія в тексті раніше
                    raise _Unseen(f"Усередині {eid}: {e}") from None
                except HaToolError as e:
                    _no(f"Усередині {eid}: {e}")

    def _member(self, eid: str, member: str, notes: list[str]) -> None:
        try:
            self(member, notes)
        except _Unseen:
            raise
        except HaToolError as e:
            _no(f"Усередині {eid}: {e}")


def _loose(data, protected: list[str]) -> None:
    """Сутності всередині data (scene.apply, scene.create) — ключі й значення."""
    if isinstance(data, dict):
        for k, v in data.items():
            for eid in _ids(str(k)):
                why = _entity_problem(eid, protected)
                if why:
                    _no(why)
            _loose(v, protected)
    elif isinstance(data, list):
        for x in data:
            _loose(x, protected)
    elif isinstance(data, str):
        for eid in _ids(data):
            why = _entity_problem(eid, protected)
            if why:
                _no(why)


_NOT_ACTIONS = ("condition", "conditions", "if", "while", "until", "wait_for_trigger", "wait_template", "trigger", "triggers")


def scan(node, protected: list[str], notes: list[str], had: frozenset = frozenset(), follow: "Follow | None" = None) -> None:
    """Пройти дії автоматизації. Небезпечне → HaToolError; неочевидне → рядок у notes для власника.
    had — служби, що вже були в чинному тексті: системну службу, яку написала людина, агент може лишити, але не додати."""
    follow = follow or Follow(protected)
    if isinstance(node, list):
        for x in node:
            scan(x, protected, notes, had, follow)
        return
    if not isinstance(node, dict):
        return
    if "service_template" in node:
        _no("service_template: назва служби шаблоном не дозволена — не видно, що саме виконається. Запишіть варіанти через choose.")
    if "condition" in node and not ({"action", "service", "then", "sequence"} & set(node)):
        return                              # сама умова: читати замок можна
    service = node.get("action", node.get("service"))
    if isinstance(service, str):
        if "{" in service:
            _no("Назва служби шаблоном не дозволена: не видно, що саме виконається. Запишіть варіанти через choose.")
        service = service.strip().lower()
        if service.split(".")[0] in FORBIDDEN:
            _no(_service_problem(service))
        if any(fnmatch.fnmatch(service, p) for p in BAD_SERVICES):
            if not follow.was(node):                  # лишити можна лише саму дію людини, без жодної зміни: та сама назва служби — не те саме
                _no(f"{service}: ця служба агентам недоступна й в автоматизації.")
            notes.append(f"{service}: була в тексті раніше.")
        domain = service.split(".")[0]
        if domain not in CALLABLE and domain not in BODY_EXTRA and service not in READ_SERVICES and not follow.was(node):
            _no(f"{service}: службу цього домену агент до автоматизації не додає — її ціль тут не перевірити. Це робить людина в Home Assistant.")
        old_node = follow.was(node)
        raw = [node.get("data"), node.get("data_template")]                   # data_template — давній запис data, діє так само
        data = {k: v for d in reversed(raw) if isinstance(d, dict) for k, v in d.items()}
        rest = {k: v for k, v in data.items() if k not in _TARGET_KEYS}
        tdict = node["target"] if isinstance(node.get("target"), dict) else {}
        tgt = {k: [src[k] for src in (tdict, node, data) if src.get(k) is not None] for k in _TARGET_KEYS}
        target = [node.get("target"), tgt, [d for d in raw if d is not None and not isinstance(d, dict)]]
        templated = bool(_TPL.search(json.dumps(target, ensure_ascii=False, default=str)))
        wide = any(_flat(tgt[k]) for k in _TARGET_KEYS[1:]) or bool(set(tdict) - {"entity_id"})
        foreign = domain not in CALLABLE          # служба інтеграції (nuki.lock_n_go): діє не на «свій» домен сутностей

        def go(eid: str) -> None:
            try:
                follow(eid, notes, run=_run(service, eid))
            except _Unseen as e:                  # невидиме лишається лише там, де його написала людина
                if not old_node:
                    raise
                follow.tolerated = True
                notes.append(f"{e} У тексті це було раніше.")

        def fan(eids: list[str], what: str) -> None:
            follow.budget += len(eids)            # ширина — не глибина: сто ламп у зоні не «вкладені виклики»
            for eid in eids:
                try:
                    go(eid)
                except _Unseen:
                    raise
                except HaToolError as e:
                    _no(f"{service} {what} {e}")

        if domain in _TEXT_ONLY or service in READ_SERVICES:
            pass                                  # сповіщення й записи в журнал: сутність там — лише згадка
        elif foreign and old_node:
            notes.append(f"{service}: служба інтеграції, її ціль тут не перевіряється; у тексті це було раніше.")
        else:
            for eid in _ids([node.get("target"), tgt["entity_id"], target[2]]):
                go(eid)
            plain = [p.strip() for v in _strings(tgt["entity_id"]) if not re.search(r"[{}%]", v) for p in v.split(",") if p.strip()]
            for v in plain:                       # редактор і HA приймають ще й номер сутності в реєстрі
                if v.lower() in ("all", "none") or _EID.fullmatch(v.lower()):
                    continue
                eid = next((e for e, r in ht._registry().items() if r.get("reg_id") == v), None)
                if not eid:
                    _no(f"{service}: «{v[:40]}» — не id сутності. Назвіть сутності поіменно.")
                go(eid)
            if any(v.lower() == "all" for v in plain):                         # «усі сутності домену»
                if domain == "homeassistant" or foreign:
                    _no(f"{service} для всіх сутностей зачепить і замки з воротами. Назвіть сутності або службу домену (light.turn_off).")
                fan(sorted(e for e in follow.rows() if e.split(".")[0] == domain), "для всіх сутностей домену зачепить і закрите.")
            if domain == "script" and service not in ("script.turn_on", "script.turn_off", "script.toggle", "script.reload"):
                go(service)
            if domain in _DATA_ROUTES:                                         # змінні скрипта, склад сцени чи групи: сутність у них стає ціллю
                _loose(rest, protected)
                if domain != "script" and _TPL.search(json.dumps(rest, ensure_ascii=False, default=str)):
                    if not old_node:
                        raise _Unseen(f"{service}: склад обчислює шаблон, тож не видно, чого він торкнеться. Назвіть сутності поіменно.")
                    follow.tolerated = True
                    notes.append(f"{service}: склад обчислює шаблон; у тексті це було раніше.")
            if (templated or wide) and service in ("script.turn_on", "script.toggle", "scene.turn_on", "automation.trigger"):
                _no(f"{service}: ціль має бути названа поіменно, інакше не видно, що запуститься.")
            if wide:
                if domain == "homeassistant":
                    _no(f"{service} для цілої зони чи пристрою зачепить і замки з воротами. Назвіть сутності або службу домену (light.turn_off).")
                if not templated:
                    fan(sorted(_reach(tgt, None if foreign else domain)), "діє на всю зону, мітку чи пристрій, а там є закрите.")
                notes.append(f"{service} діє на всю зону, мітку чи пристрій.")
            if templated:
                if domain == "homeassistant":
                    _no(f"{service} із ціллю-шаблоном не дозволено: не видно, чого торкнеться. Візьміть службу домену.")
                if foreign or follow.could(domain):
                    if not old_node:
                        raise _Unseen(f"{service}: ціль обчислює шаблон, а серед сутностей «{domain}» є закриті від агентів, тож не видно, "
                                      "чого вона торкнеться. Назвіть сутності поіменно.")
                    follow.tolerated = True
                notes.append(f"{service}: ціль обчислює шаблон.")
        if domain in ("button", "input_button"):
            notes.append(f"{service}: що саме робить кнопка, з назви не видно.")
    elif service is not None:
        _no("Поле action має бути рядком на кшталт light.turn_on.")
    if "scene" in node and isinstance(node["scene"], str):
        follow(node["scene"], notes)
    if isinstance(node.get("event"), str):
        notes.append(f"Подія «{node['event'][:60]}»: її можуть слухати інші автоматизації.")
    if "device_id" in node and "domain" in node:                              # дія пристрою з редактора
        dom = node["domain"]
        if not isinstance(dom, str):
            _no("Дія пристрою: поле domain має бути рядком.")
        if dom in FORBIDDEN:
            _no(f"Дія пристрою домену {dom}: агентам недоступна. Це робить людина в Home Assistant.")
        ref = str(node.get("entity_id") or "")
        if ref:                                                               # редактор пише не id сутності, а її номер у реєстрі
            eid = ref if "." in ref else next((e for e, r in ht._registry().items() if r.get("reg_id") == ref), None)
            if eid:
                follow(eid, notes)
            elif not follow.was(node):
                _no("Дія пристрою посилається на сутність, якої немає в реєстрі: не видно, чого вона торкнеться.")
            else:
                notes.append("Дія пристрою посилається на невідому сутність; у тексті це було раніше.")
        elif not follow.was(node):                                            # без сутності: команда самому пристрою
            if dom in ("mqtt", "zha", "zwave_js"):
                _no(f"Дія пристрою через {dom}: що саме вона зробить, звідси не видно. Це робить людина в Home Assistant.")
            for eid in sorted(_reach({"device_id": node.get("device_id")}, None)):
                why = _entity_problem(eid, protected)
                if why:
                    _no(f"Дія пристрою, на якому є закрите. {why}")
        if dom in ("mqtt", "zha", "zwave_js"):
            notes.append(f"Дія пристрою через {dom}.")
    for k, v in node.items():
        if k not in _NOT_ACTIONS and k not in ("data", "data_template", "target", "variables", "metadata", "event_data"):
            scan(v, protected, notes, had, follow)


def _services(node) -> list[str]:
    if isinstance(node, list):
        return [s for x in node for s in _services(x)]
    if not isinstance(node, dict):
        return []
    own = node.get("action", node.get("service"))
    return ([own.strip().lower()] if isinstance(own, str) else []) + [s for v in node.values() for s in _services(v)]


# Наприкінці, бо ha_tools сам імпортує цей модуль; потрібне лише під час викликів. Імпортувати цей модуль — через ha_tools.
from . import ha_tools as ht  # noqa: E402

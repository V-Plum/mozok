"""Перевірки й дії плагіна, описані в plugin.yaml без коду: що в них має бути й чого вони не торкаються ніколи."""
from __future__ import annotations
import time

from .home import HomeError, link
from .plugin_checks import entity_problems, http_problem, tcp_problem
from .plugin_api import Api, PluginError

# Фізично небезпечне: описом без коду не вмикається взагалі, хоч би який ризик записано.
FORBIDDEN = ("lock", "alarm_control_panel", "valve", "cover", "siren", "lawn_mower")
OPAQUE = ("script", "scene", "automation", "group", "python_script", "shell_command", "rest_command", "pyscript")


def service_guard(a: dict) -> None:
    """Описова дія не може торкатись фізично небезпечного — навіть за підтвердженням."""
    dom = str(a.get("service") or "").partition(".")[0]
    data = {**(a.get("data") or {}), **(a.get("target") or {})}
    if "." not in str(a.get("service") or ""):
        raise PluginError(f"дія «{a.get('id')}»: service має вигляд домен.послуга")
    ids = data.get("entity_id") or []
    ids = [x.strip() for x in ids.split(",")] if isinstance(ids, str) else list(ids)
    if dom in FORBIDDEN or any(str(i).partition(".")[0].strip().lower() in FORBIDDEN or str(i).strip().lower() == "all" for i in ids):
        raise PluginError(f"дія «{a.get('id')}»: замки, ворота, клапани, сигналізація й сирени описом не вмикаються")
    if dom == "homeassistant" and str(a["service"]).partition(".")[2] not in ("turn_on", "turn_off", "toggle", "update_entity", "reload_config_entry"):
        raise PluginError(f"дія «{a.get('id')}»: службові дії Home Assistant виконує сам Mozok")
    if any(k in data for k in ("area_id", "device_id", "label_id", "floor_id")):
        raise PluginError(f"дія «{a.get('id')}»: вкажіть сутності поіменно, без кімнат і міток")


class Described:
    """Частина Plugins: перевірка й дія з опису."""

    @staticmethod
    def _yaml_check(api: Api, c: dict) -> None:
        for k in ("id", "title"):
            if not c.get(k):
                raise PluginError(f"у перевірці немає поля {k}")
        cid = f"{api.id}.{c['id']}"
        kinds = [k for k in ("http", "tcp") if c.get(k)]
        ent = any(c.get(k) is not None for k in ("entity", "entities", "device_class"))
        if len(kinds) + ent != 1:
            raise PluginError(f"перевірка «{c['id']}»: потрібне рівно одне з entity / device_class, http, tcp")
        if ent:
            if all(c.get(k) is None for k in ("above", "below", "state", "not_state")):
                raise PluginError(f"перевірка «{c['id']}»: немає умови above, below, state або not_state")
            run = lambda _w, m, _a: entity_problems(cid, c, link.states(), time.time(), m)
        else:
            fn = http_problem if kinds[0] == "http" else tcp_problem
            run = lambda _w, _m, _a: fn(cid, c)
        try:
            api.check(cid, str(c["title"]), str(c.get("group") or "ha"), (cid + ":",), str(c.get("ok") or c["title"]), run, str(c.get("summary") or ""))
        except ValueError as e:
            raise PluginError(str(e)) from None

    @staticmethod
    def _yaml_action(api: Api, a: dict) -> None:
        from .actions import ActionError
        if not a.get("id") or not a.get("title"):
            raise PluginError("у дії немає поля id або title")
        service_guard(a)
        dom, _, srv = str(a["service"]).partition(".")
        risk = str(a.get("risk") or "confirm")
        if risk not in ("safe", "confirm"):
            raise PluginError(f"дія «{a['id']}»: ризик — safe або confirm")
        ids = str((a.get("data") or {}).get("entity_id") or (a.get("target") or {}).get("entity_id") or "")
        if dom in OPAQUE or any(x + "." in ids for x in OPAQUE):
            risk = "confirm"                  # що саме робить скрипт, звідси не видно: лише за підтвердженням

        def entities():
            both = {**(a.get("data") or {}), **(a.get("target") or {})}
            eids = both.get("entity_id") or []
            return [x.strip() for x in eids.split(",") if x.strip()] if isinstance(eids, str) else [str(x) for x in eids]

        def preview(_params):
            from . import foresee
            return foresee.service(str(a["service"]), entities(), {k: v for k, v in (a.get("data") or {}).items() if k != "entity_id"})

        def run(_params):
            from . import ha_tools
            eids = entities()
            why = ha_tools.call_problem(api.facade, str(a["service"]), eids, a.get("data") or {})
            if why:                           # список власника діє і на дії плагінів, навіть рівня safe
                raise ActionError(why)
            try:
                link.request("POST", f"/api/services/{dom}/{srv}", {**(a.get("data") or {}), **(a.get("target") or {})}, timeout=60)
            except (HomeError, OSError) as e:
                raise ActionError(f"Home Assistant не виконав дію: {e}") from None
            return str(a.get("done") or "Виконано.")
        api.action(f"{api.id}.{a['id']}", str(a["title"]), risk, str(a.get("summary") or f"Викличе {a['service']} у Home Assistant."),
                   run, target=str(a.get("target_name") or ids or a["service"]), preview=preview, params={})

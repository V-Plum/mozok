"""Дані (AH-160, AH-172): модель будинку, колектор, база поведінки."""
from __future__ import annotations
from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from .. import i18n
from ..facade import ServiceFacade
from .http_base import LOCAL_ONLY, _Json, _num


def routes(facade: ServiceFacade, g) -> list:
    deny, lan, lang_of, v1 = g.deny, g.lan, g.lang_of, g.v1

    # ---- дані: модель будинку, колектор, база (AH-160) ----
    def _data(fn, *a, code=502):
        async def run():
            from ..data import DataError
            try:
                return _Json(await run_in_threadpool(fn, *a))
            except DataError as e:
                return _Json({"error": str(e)}, status_code=code)
        return run()

    async def data_model(_r):
        return await _data(facade.model.describe)

    async def data_entities(r):
        q = r.query_params
        return await _data(facade.model.entities, q.get("q", ""), q.get("zone", ""), q.get("role", ""), _num(q.get("limit"), 200))

    async def data_model_check(r):
        return await _data(facade.model.check, r.state.actor)

    async def data_model_regenerate(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not (isinstance(body, dict) and body.get("confirmed")):
            return _Json({"error": "потрібне підтвердження", "needs_confirmation": True}, status_code=409)
        return await _data(facade.model.regenerate, r.state.actor)

    async def data_collector(_r):
        return await _data(facade.behavior.collector)

    async def data_collector_pause(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict) or not isinstance(body.get("paused"), bool):
            return _Json({"error": "paused: true|false"}, status_code=400)
        if body["paused"] and not body.get("confirmed"):
            return _Json({"error": "потрібне підтвердження", "needs_confirmation": True}, status_code=409)
        return await _data(facade.behavior.set_pause, body["paused"], r.state.actor, code=400)

    async def data_store(_r):
        return await _data(facade.behavior.store)

    async def data_slice(r):
        q = r.query_params
        return await _data(facade.behavior.slice, q.get("dimension", "role"), _num(q.get("hours"), 24),
                           q.get("zone", ""), q.get("role", ""), _num(q.get("top"), 20), code=400)

    async def data_heat(r):
        return await _data(facade.behavior.heat, _num(r.query_params.get("days"), 7))

    async def data_patterns(r):
        q = r.query_params
        return await _data(facade.behavior.patterns, _num(q.get("hours"), 168), q.get("automated") != "1", q.get("refresh") == "1")

    # ---- дані, AH-172: зона з пристроями, налаштування колектора, цілість і експорт бази ----
    async def data_zone(r):
        return await _data(facade.model.zone, r.query_params.get("id", ""), code=404)

    async def data_settings_get(_r):
        return await _data(facade.behavior.settings, code=400)

    async def data_settings_set(r):
        """{"patch": {roles?, extra_domains?, retention_days?, bands?} | {"reset": true}}. Прибирання ролі чи типу —
        "confirmed": true. Скорочення терміну зберігання — небезпечне: лише з вікна і "confirm" = новий термін цифрами.
        Без підтвердження — 409 з планом (що зміниться і що колектор згодом прибере)."""
        from ..data import DataError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        try:
            plan = await run_in_threadpool(facade.behavior.plan_settings, body.get("patch"))
            if plan["risk"] == "dangerous":
                if lan:
                    return deny(i18n.tr(LOCAL_ONLY, lang_of(r)), "local_only")
                if body.get("confirm") != str(plan["retention"]["now"]):
                    return _Json({"error": "потрібне підтвердження", "needs_confirmation": True, "plan": plan}, status_code=409)
            elif plan["risk"] == "confirm" and not body.get("confirmed"):
                return _Json({"error": "потрібне підтвердження", "needs_confirmation": True, "plan": plan}, status_code=409)
            return _Json(await run_in_threadpool(facade.behavior.set_settings, body.get("patch"), r.state.actor, True))
        except DataError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def data_verify(r):
        return await _data(facade.behavior.verify, r.state.actor, code=400)

    async def data_export(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        return await _data(facade.behavior.export, _num(body.get("hours"), 24), str(body.get("zone") or ""), str(body.get("role") or ""),
                           str(body.get("format") or "csv"), r.state.actor, code=400)

    return [
        Route("/api/v1/data/model", v1(data_model), methods=["GET"]),
        Route("/api/v1/data/model/entities", v1(data_entities), methods=["GET"]),
        Route("/api/v1/data/model/check", v1(data_model_check, "act"), methods=["POST"]),
        Route("/api/v1/data/model/regenerate", v1(data_model_regenerate, "act"), methods=["POST"]),
        Route("/api/v1/data/collector", v1(data_collector), methods=["GET"]),
        Route("/api/v1/data/collector/pause", v1(data_collector_pause, "act"), methods=["POST"]),
        Route("/api/v1/data/store", v1(data_store), methods=["GET"]),
        Route("/api/v1/data/slice", v1(data_slice), methods=["GET"]),
        Route("/api/v1/data/patterns", v1(data_patterns), methods=["GET"]),
        Route("/api/v1/data/heat", v1(data_heat), methods=["GET"]),
        Route("/api/v1/data/model/zone", v1(data_zone), methods=["GET"]),
        Route("/api/v1/data/collector/settings", v1(data_settings_get), methods=["GET"]),
        Route("/api/v1/data/collector/settings", v1(data_settings_set, "act"), methods=["POST"]),
        Route("/api/v1/data/store/verify", v1(data_verify, "act"), methods=["POST"]),
        Route("/api/v1/data/store/export", v1(data_export, "local"), methods=["POST"]),
    ]

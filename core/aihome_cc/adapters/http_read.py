"""Маршрути читання v0 для агентів і старих споживачів: стан дому й поведінка мешканців (AH-255)."""
from __future__ import annotations
from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from .. import __version__
from ..facade import ServiceFacade
from .http_base import _Json, _num


def health_routes(facade: ServiceFacade, g) -> list:
    v0 = g.v0

    async def health(_r):
        return _Json({"status": "ok", "app": "mozok", "version": __version__})      # за «app» оболонка й друге ядро відрізняють Mozok від чужої програми на порту (AH-261), за версією оновлення Linux знає, що запустилось нове (AH-318)

    async def status(_r):
        return _Json(facade.status())

    async def telemetry(_r):
        return _Json(facade.telemetry())

    async def behavior(r):
        q = r.query_params
        return _Json(await run_in_threadpool(
            facade.query_behavior, q.get("dimension", "role"), _num(q.get("hours"), 24),
            _num(q.get("top"), 15), q.get("zone"), q.get("role")))

    async def behavior_summary(r):
        q = r.query_params
        return _Json(await run_in_threadpool(
            facade.behavior_summary, _num(q.get("hours"), 24), _num(q.get("top"), 10)))

    async def patterns(r):
        q = r.query_params
        return _Json(await run_in_threadpool(lambda: facade.behavior_patterns(
            hours=_num(q.get("hours"), 168), window_sec=_num(q.get("window_sec"), 120),
            min_support=_num(q.get("min_support"), 5), min_lift=float(q.get("min_lift", 2)),
            top=_num(q.get("top"), 25), zone=q.get("zone"), role=q.get("role"),
            exclude_automated=q.get("exclude_automated") in ("1", "true", "yes"))))

    async def patterns_report(r):
        q = r.query_params
        return _Json(await run_in_threadpool(lambda: facade.behavior_report(
            hours=_num(q.get("hours"), 336), window_sec=_num(q.get("window_sec"), 180),
            min_support=_num(q.get("min_support"), 8), min_lift=float(q.get("min_lift", 4)),
            top=_num(q.get("top"), 40))))

    return [
        Route("/health", health),
        Route("/status", v0(status)),
        Route("/telemetry", v0(telemetry)),
        Route("/behavior", v0(behavior)),
        Route("/behavior/summary", v0(behavior_summary)),
        Route("/patterns", v0(patterns)),
        Route("/patterns/report", v0(patterns_report)),
    ]

"""Копії: стан цілей, знімки restic, відновлення в окрему теку, налаштування."""
from __future__ import annotations
from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from .. import i18n
from ..facade import ServiceFacade
from .http_base import FULL_ONLY, _Json


def routes(facade: ServiceFacade, g) -> list:
    deny, lang_of, level_of, v1 = g.deny, g.lang_of, g.level_of, g.v1

    # ---- бекапи: стан цілей, знімки restic, відновлення в окрему теку ----
    async def backups_get(_r):
        return _Json(await run_in_threadpool(facade.backups.describe))

    async def backups_snapshots(r):
        from ..backups import BackupError
        try:
            snaps = await run_in_threadpool(facade.backups.snapshots, r.query_params.get("refresh") == "1", r.query_params.get("target"))
        except BackupError as e:
            return _Json({"error": str(e)}, status_code=502)
        return _Json({"snapshots": snaps})

    async def backups_archives(r):
        """Архіви на Home Assistant (AH-171): назва, розмір, дата. Лише перелік."""
        from ..backups import BackupError
        try:
            items = await run_in_threadpool(facade.backups.archives, r.query_params.get("refresh") == "1", r.query_params.get("target"))
        except BackupError as e:
            return _Json({"error": str(e)}, status_code=502)
        return _Json({"archives": items})

    async def backups_restore(r):
        """{"snapshot": id, "path": "docs", "confirm": id} — лише з вікна; confirm — введений id знімка."""
        from ..backups import BackupError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict) or not isinstance(body.get("snapshot"), str) or not isinstance(body.get("path", ""), str):
            return _Json({"error": "snapshot, path"}, status_code=400)
        if body.get("confirm") != body["snapshot"]:
            return _Json({"error": "потрібне підтвердження", "needs_confirmation": True}, status_code=409)
        try:
            await run_in_threadpool(facade.backups.start_restore, body["snapshot"], body.get("path", ""), r.state.actor,
                                    str(body["target"]) if body.get("target") else None)
        except BackupError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(await run_in_threadpool(facade.backups.describe))

    async def backups_set(r):
        """Налаштування копій (AH-179): {"save": запис} | {"delete": id} | {"exclude": [...]} | {"probe": місце}.
        З пристрою мережі — лише повний рівень: запис копії називає теки й місце призначення, а перевірка місця
        звертається до названої адреси. Запуск і перевірка наявних копій — це завдання й дії, вони лишаються рівню «дії».
        Зміна, що послаблює захист, без "confirmed" повертає 409 з переліком наслідків."""
        from ..backup_records import RecordError
        from ..backups import BackupError, NeedsConfirmation
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if level_of(r) != "full":      # нова копія — це «ці теки — у те місце», тобто винесення файлів (AH-286): рівень «дії» лише запускає наявні
            return deny(i18n.tr(FULL_ONLY, lang_of(r)), "full_only")
        sure, by, bk = body.get("confirmed") is True, r.state.actor, facade.backups
        try:
            if isinstance(body.get("save"), dict):
                out = await run_in_threadpool(bk.save_record, body["save"], sure, by)
            elif isinstance(body.get("delete"), str):
                if not sure:
                    raise NeedsConfirmation(["копія більше не робитиметься; уже зроблене лишиться на місці"])
                out = await run_in_threadpool(bk.delete_record, body["delete"], by)
            elif isinstance(body.get("exclude"), list):
                out = await run_in_threadpool(bk.save_exclude, body["exclude"], sure, by)
            elif isinstance(body.get("probe"), dict):
                out = await run_in_threadpool(bk.probe_raw, body["probe"])
            else:
                return _Json({"error": "save, delete, exclude або probe"}, status_code=400)
        except NeedsConfirmation as e:
            return _Json({"error": str(e), "needs_confirmation": True, "reasons": [{"title": x} for x in e.reasons]}, status_code=409)
        except (BackupError, RecordError) as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(out)

    return [
        Route("/api/v1/backups", v1(backups_get), methods=["GET"]),
        Route("/api/v1/backups", v1(backups_set, "act"), methods=["POST"]),
        Route("/api/v1/backups/snapshots", v1(backups_snapshots), methods=["GET"]),
        Route("/api/v1/backups/restore", v1(backups_restore, "local"), methods=["POST"]),
        Route("/api/v1/backups/archives", v1(backups_archives), methods=["GET"]),
    ]

"""Власні ролі агентів (AH-302): перелік і зміни з вікна. Агентам цих адрес не видно: у переліку їхніх інструментів ролей немає."""
from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from .. import own_roles
from ..facade import ServiceFacade
from ..role_store import RoleError
from .http_base import _Json


def routes(facade: ServiceFacade, g) -> list:
    async def roles_get(_r):
        return _Json(await run_in_threadpool(facade.roles.describe))

    async def roles_post(r):
        """{"save": {…}} | {"remove": id} | {"accept": true}"""
        try:
            body = await r.json()
        except ValueError:
            body = None
        body = body if isinstance(body, dict) else {}
        store, who = facade.roles, r.state.actor
        try:
            if isinstance(body.get("save"), dict):
                was = own_roles.find(str(body["save"].get("id")))
                row = await run_in_threadpool(store.save, body["save"])
                facade.journal.add(who, "roles.save", True, f"Роль агентів «{row['title']}»: збережено",
                                   {**({"was": own_roles.brief(was)} if was else {}), "now": own_roles.brief(row)})
            elif isinstance(body.get("remove"), str):
                title = await run_in_threadpool(store.remove, body["remove"])
                facade.journal.add(who, "roles.remove", True, f"Роль агентів «{title}»: вилучено")
            elif body.get("accept") is True:
                await run_in_threadpool(store.accept)
                facade.journal.add(who, "roles.unsigned", True, "Власні ролі агентів, змінені не через Mozok, переглянуто: перелік почато заново")
            else:
                return _Json({"error": "Невідома дія."}, status_code=400)
        except RoleError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(await run_in_threadpool(store.describe))

    return [Route("/api/v1/roles", g.v1(roles_get, "agents-read"), methods=["GET"]), Route("/api/v1/roles", g.v1(roles_post, "agents"), methods=["POST"])]

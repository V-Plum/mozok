"""Дошка доручень (AH-234): читання й дії власника."""
from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from ..agents import AgentError
from ..facade import ServiceFacade
from .http_base import _Json

MAX_MINUTES = 240


def routes(facade: ServiceFacade, g) -> list:
    v1 = g.v1

    async def board_get(_r):
        return _Json(await run_in_threadpool(facade.board.describe))

    def _do(body: dict, who: str) -> str | None:
        """Одна дія; повертає розмову, яку відкрито для задачі."""
        b, opened = facade.board, None
        if isinstance(body.get("save"), dict):
            r = b.save(body["save"], who)
            action, said = "save", "збережено"
        elif "accept" in body:
            r = b.accept(body["accept"])
            action, said = "accept", "власник погодився, вона в черзі"
        elif "release" in body:
            r = b.release(body["release"])
            action, said = "release", "повернуто в чергу"
        elif isinstance(body.get("close"), dict):
            r = b.close(body["close"].get("id"), body["close"].get("state"))
            action, said = "close", "зроблено" if r["state"] == "done" else "знято з дошки"
        elif "remove" in body:
            r = b.remove(body["remove"])
            action, said = "remove", "видалено"
        elif isinstance(body.get("answer"), dict):
            r = b.answer(body["answer"].get("id"), body["answer"].get("text"), who, body["answer"].get("ask"))
            action, said = "answer", "власник відповів агентові"
        elif isinstance(body.get("give"), dict):
            minutes = body["give"].get("minutes") or 0
            if isinstance(minutes, bool) or not isinstance(minutes, int) or not 0 <= minutes <= MAX_MINUTES:
                raise AgentError(f"Межа часу: від 0 до {MAX_MINUTES} хвилин.")
            r = b.give(body["give"].get("id"), who, str(body["give"].get("model") or ""), minutes)
            action, said, opened = "give", "віддано новій розмові", r["chat"]
        else:
            raise AgentError("Невідома дія.")
        facade.journal.add(who, "board." + action, True, f"Задача №{r['id']} «{r['name']}»: {said}")
        return opened

    async def board_post(r):
        """{"save": {...}} | {"accept": id} | {"release": id} | {"close": {id, state}} | {"remove": id} | {"answer": {id, text, ask}} | {"give": {id, model, minutes}}"""
        try:
            body = await r.json()
        except ValueError:
            body = {}
        try:
            opened = await run_in_threadpool(_do, body if isinstance(body, dict) else {}, r.state.actor)
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(dict(await run_in_threadpool(facade.board.describe), **({"opened": opened} if opened else {})))

    return [Route("/api/v1/board", v1(board_get, "agents-read"), methods=["GET"]),
            Route("/api/v1/board", v1(board_post, "agents"), methods=["POST"])]

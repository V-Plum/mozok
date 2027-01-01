"""Запити на схвалення, сталі дозволи, схвалення з Telegram (AH-170) і адаптація під користувача (AH-197)."""
from __future__ import annotations
from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from .. import approval_params, i18n, state as state_mod
from ..actions import ORIGIN
from ..approval_origin import origin_of
from ..facade import ServiceFacade
from .http_base import DISK_FAILED, FULL_ONLY, _Json, agents_off


def routes(facade: ServiceFacade, g) -> list:
    deny, lang_of, level_of, local_only, v1 = g.deny, g.lang_of, g.level_of, g.local_only, g.v1

    # ---- запити на схвалення: рішення власника ----
    def approvals_for(r, decided=None) -> dict:
        """Запити на схвалення для того, хто питає: без тексту агентів для пристрою без повного рівня (і у відповіді на рішення)."""
        out, lv = facade.gateway.describe(), level_of(r)
        if lv != "full":
            out = dict(out, pending=state_mod.slim_approvals(out.get("pending"), lv), recent=[{k: v for k, v in a.items() if k not in ("args", "shown_params", "rule")} for a in state_mod.slim_approvals(out.get("recent"), lv) or []], rules=approval_params.slim_rules(out.get("rules"), lv))
        if decided is not None:
            out = dict(out, decided=state_mod.slim_approvals([decided], lv)[0])
        return out

    async def approvals_get(r):
        return _Json(await run_in_threadpool(approvals_for, r))

    async def approval_post(r):
        from ..agent_gateway import GatewayError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body.get("approve"), bool):
            return _Json({"error": "approve: true або false"}, status_code=400)
        m = body.get("minutes")
        if m is not None and (isinstance(m, bool) or not isinstance(m, int)):
            return _Json({"error": "minutes: ціле число хвилин"}, status_code=400)
        if (body.get("always") is True or m) and level_of(r) != "full":      # «завжди» й «на годину» — це вже сталий дозвіл агентам
            return deny(i18n.tr(FULL_ONLY, lang_of(r)), "full_only")
        if level_of(r) != "full":                  # текст одного агента іншому цей пристрій не бачить — то й не вирішує наосліп
            try:
                if (await run_in_threadpool(facade.gateway.approvals.get, r.path_params["approval_id"])).get("tool") == "agent_send":
                    return deny(i18n.tr(FULL_ONLY, lang_of(r)), "full_only")
            except KeyError:
                pass
        rid = r.path_params["approval_id"]

        def decide():
            token = ORIGIN.set(origin_of(facade.gateway.approvals, rid))
            try:
                return facade.gateway.decide(rid, body["approve"], r.state.actor, body.get("always") is True, body.get("minutes"))
            finally:
                ORIGIN.reset(token)
        try:
            rec = await run_in_threadpool(decide)
        except KeyError:
            return _Json({"error": "unknown approval"}, status_code=404)
        except GatewayError as e:
            return _Json({"error": str(e)}, status_code=409)
        return _Json(await run_in_threadpool(approvals_for, r, rec))

    async def opinion_post(r):
        """{"ask": id запиту} — спитати другого агента; {"mode": auto|ask|off} — коли питати (AH-236)."""
        from ..second_opinion import OpinionError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        body, op = body if isinstance(body, dict) else {}, facade.opinions
        try:
            if isinstance(body.get("ask"), str):
                await run_in_threadpool(op.ask, body["ask"])
            elif "mode" in body:
                value = await run_in_threadpool(op.set_mode, body["mode"])
                facade.journal.add(r.state.actor, "agents.opinion", True, "Друга думка про запити агентів: " + {"auto": "для кожного запиту", "ask": "лише кнопкою", "off": "вимкнено"}[value])
            else:
                return _Json({"error": "ask або mode"}, status_code=400)
        except KeyError:
            return _Json({"error": "unknown approval"}, status_code=404)
        except OpinionError as e:
            return _Json({"error": str(e)}, status_code=409)
        except OSError:
            return _Json({"error": i18n.tr(DISK_FAILED, lang_of(r))}, status_code=503)
        return _Json(await run_in_threadpool(approvals_for, r))

    async def adapt_get(_r):
        return _Json(await run_in_threadpool(facade.adapt.describe))

    async def adapt_set(r):
        """{"reset": розділ|"all"} | {"rollback": id} | {"standard": bool} | {"accept": true}. Нове значення дає лише запит агента."""
        from ..adapt import AdaptError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        try:
            return _Json(await run_in_threadpool(facade.adapt.change, body if isinstance(body, dict) else {}, r.state.actor))
        except AdaptError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def approval_tg_get(r):
        tg = getattr(facade, "tg_approve", None)
        return _Json(g.hide_code(r, await run_in_threadpool(tg.describe)) if tg is not None else {})

    async def approval_tg_set(r):
        """Бот для схвалень (AH-170): токен, код, затримка. Лише з вікна: хто тут власник, вирішує людина за комп'ютером."""
        from ..telegram import TelegramError
        if facade.tg_approve is None:
            return deny(i18n.tr(agents_off(facade), lang_of(r)), "agents_off")
        try:
            body = await r.json()
        except ValueError:
            body = {}
        try:
            return _Json(await run_in_threadpool(facade.tg_approve.set, body if isinstance(body, dict) else {}, r.state.actor, lang_of(r)))
        except TelegramError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def approval_rule_post(r):
        """Відкликати сталий дозвіл: {revoke: "<key>"}. Дати його можна лише рішенням щодо запиту."""
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if isinstance(body, dict) and isinstance(body.get("key"), str) and isinstance(body.get("errands"), bool):
            try:                                   # {key, errands}: чи діє дозвіл і в дорученнях (AH-244)
                await run_in_threadpool(facade.gateway.rule_errands, body["key"], body["errands"], r.state.actor)
            except KeyError:
                return _Json({"error": "unknown rule"}, status_code=404)
            except OSError:
                return _Json({"error": i18n.tr(DISK_FAILED, lang_of(r))}, status_code=503)
            return _Json(await run_in_threadpool(facade.gateway.describe))
        if isinstance(body, dict) and body.get("accept") is True:      # «змінено не через Mozok» прочитано: перелік лишається порожнім (AH-287)
            if (no := local_only(r)) is not None:  # позначка — свідчення для власника: знімає її лише він
                return no
            try:
                await run_in_threadpool(facade.gateway.accept_rules, r.state.actor)
            except OSError:
                return _Json({"error": i18n.tr(DISK_FAILED, lang_of(r))}, status_code=503)
            return _Json(await run_in_threadpool(facade.gateway.describe))
        if not isinstance(body, dict) or not isinstance(body.get("revoke"), str):
            return _Json({"error": "revoke: ключ дозволу"}, status_code=400)
        try:
            await run_in_threadpool(facade.gateway.revoke, body["revoke"], r.state.actor)
        except KeyError:
            return _Json({"error": "unknown rule"}, status_code=404)
        except OSError:
            return _Json({"error": i18n.tr(DISK_FAILED, lang_of(r))}, status_code=503)
        return _Json(await run_in_threadpool(facade.gateway.describe))

    return [
        Route("/api/v1/approvals", v1(approvals_get), methods=["GET"]),
        Route("/api/v1/approvals/rules", v1(approval_rule_post, "agents"), methods=["POST"]),      # сталий дозвіл агентам — це вже про агентів
        Route("/api/v1/opinion", v1(opinion_post, "agents"), methods=["POST"]),
        Route("/api/v1/adapt", v1(adapt_get, "local"), methods=["GET"]),
        Route("/api/v1/adapt", v1(adapt_set, "local"), methods=["POST"]),
        Route("/api/v1/approvals/telegram", v1(approval_tg_get, "local"), methods=["GET"]),
        Route("/api/v1/approvals/telegram", v1(approval_tg_set, "local"), methods=["POST"]),
        Route("/api/v1/approvals/{approval_id}", v1(approval_post, "act"), methods=["POST"]),
    ]

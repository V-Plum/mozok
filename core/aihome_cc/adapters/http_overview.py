"""Огляд дому: стан, дії, журнал, інциденти, перевірки, завдання, служби, сповіщення і живий канал подій."""
from __future__ import annotations
import asyncio
import json

from starlette.concurrency import run_in_threadpool
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocketDisconnect

from .. import approval_params, i18n, safe_json, state as state_mod
from ..actions import ActionError
from ..facade import ServiceFacade
from .http_base import AGENT_ROWS, ORIGINS, OWNER_ONLY, PING_SEC, PUSH_SEC, _Json, _num


def routes(facade: ServiceFacade, g) -> list:
    authed, lan, lang_of, level_of, local_only, owner_ok = g.authed, g.lan, g.lang_of, g.level_of, g.local_only, g.owner_ok
    session_of, state_for, v1, verifier = g.session_of, g.state_for, g.v1, g.verifier

    # ---- v1 ----
    async def get_state(r):
        return _Json(state_for(r))

    async def get_actions(_r):
        return _Json({"actions": facade.actions.list()})

    async def run_action(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        aid = r.path_params["action_id"]      # під'єднаний пристрій із правом дій запускає те саме, що й вікно (AH-242)
        if not isinstance(body, dict):
            body = {}
        act = next((a for a in facade.actions.list() if a["id"] == aid), None)
        if act is not None and act.get("risk") == "dangerous":      # небезпечне — лише з назвою цілі, яку ввела людина; звіряє ядро
            target = act.get("target") or act.get("title") or aid
            if body.get("confirmed") is not True or body.get("confirm") not in (target, i18n.tr(target, lang_of(r))):
                return _Json({"error": "потрібне підтвердження", "needs_confirmation": True}, status_code=409)
        try:
            rec = await run_in_threadpool(
                facade.actions.run, aid, r.state.actor,
                body.get("params") or {}, body.get("confirmed") is True)
        except KeyError:
            return _Json({"error": "unknown action"}, status_code=404)
        except PermissionError as e:
            return _Json({"error": str(e), "needs_confirmation": True}, status_code=409)
        except ActionError as e:
            return _Json({"ok": False, "result": str(e)})
        return _Json(rec)

    async def get_journal(r):
        limit = min(_num(r.query_params.get("limit"), 100), 500)
        if level_of(r) == "full":
            return _Json({"entries": await run_in_threadpool(facade.journal.tail, limit)})
        rows = await run_in_threadpool(facade.journal.tail, 500)      # без рядків про розмови, доручення й сесії агентів
        def slim(e):                                                  # з якої розмови й запиту — не для цього пристрою; причину невдачі «лише перегляд» не бачить і в запитах
            e = approval_params.slim_row(e)
            p = {k: v for k, v in (e.get("params") or {}).items() if k not in ("chat", "approval")}
            if str(e.get("action", "")).startswith("failed.") and level_of(r) == "view":
                return dict(e, params={k: v for k, v in p.items() if k != "error"}, result=f"{p.get('title', '')} — {p.get('target', '')}")
            return dict(e, params=p)
        return _Json({"entries": [slim(e) for e in rows if not str(e.get("action", "")).startswith(AGENT_ROWS)][:limit]})      # tail віддає найновіше першим

    async def unknown_done(r):
        """Людина перевірила, чим скінчилась дія з невідомим підсумком (AH-270)."""
        got = await run_in_threadpool(facade.unknowns.done, str((await r.json()).get("id") or ""))
        if got is not None:
            await run_in_threadpool(facade.journal.add, r.state.actor, "unknown.checked", True, got["text"])
        return _Json({"ok": got is not None})

    async def incidents_get(r):
        """Інциденти (AH-202): найновіші перші, з хронологією. Тексти — ті самі, що в перевірках огляду."""
        inc = getattr(facade, "incidents", None)
        rows = await run_in_threadpool(inc.list, min(_num(r.query_params.get("limit"), 10), 30)) if inc is not None else []
        lang = lang_of(r)
        for x in (x for i in rows for x in (*i["events"], *i["left"])):      # `message` — загальне поле: перекладаємо саме тут
            x["message"] = i18n.tr(x["message"], lang)
        return _Json({"items": i18n.localize(rows, lang), "enabled": inc is not None})

    async def set_mute(r):
        body = await r.json()
        minutes = body.get("minutes")
        if minutes is not None and (isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not 0 <= minutes <= 10080 or minutes != int(minutes)):
            return _Json({"error": "minutes: null, 0 або 1…10080"}, status_code=400)
        await run_in_threadpool(facade.set_mute, minutes)
        facade.journal.add(r.state.actor, "notifications.mute", True,
                           "Mute знято" if minutes is None else
                           "Mute до скасування" if minutes == 0 else f"Mute на {int(minutes)} хв")
        return _Json(state_mod.build(facade)["mute"])

    async def checks_get(_r):
        tel = facade.telemetry().get("watchdog") or {}
        res = tel.get("checks") or {}
        return _Json({"checks": [dict(c.public(), enabled=facade.checks.enabled(c.id), last=res.get(c.id))
                                 for c in facade.checks.all()]})

    async def check_set(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body.get("enabled"), bool):
            return _Json({"error": "enabled: true або false"}, status_code=400)
        cid = r.path_params["check_id"]
        try:
            title = facade.checks.get(cid).title
            await run_in_threadpool(facade.checks.set_enabled, cid, body["enabled"])
        except KeyError:
            return _Json({"error": "unknown check"}, status_code=404)
        facade.journal.add(r.state.actor, "checks.pause", True,
                           f"Перевірку «{title}» " + ("увімкнено" if body["enabled"] else "поставлено на паузу"))
        if body["enabled"]:
            facade.run_engine_now("watchdog")
        return _Json(state_for(r))

    async def jobs_get(_r):
        return _Json({"jobs": await run_in_threadpool(facade.jobs.list)})

    async def job_post(r):
        """{"run": true} — запустити зараз (confirmed для рівня confirm); {"paused": bool} — пауза."""
        from ..jobs import JobError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        jid = r.path_params["job_id"]
        job = next((j for j in facade.jobs.list() if j["id"] == jid), None)
        if job is None:
            return _Json({"error": "unknown job"}, status_code=404)
        try:
            if body.get("run"):
                if job["risk"] != "safe" and body.get("confirmed") is not True:
                    return _Json({"error": "потрібне підтвердження", "needs_confirmation": True}, status_code=409)
                text = await run_in_threadpool(facade.jobs.run_now, jid)
                facade.journal.add(r.state.actor, "jobs.run", True, f"Запущено завдання «{job['title']}»")
            elif isinstance(body.get("paused"), bool):
                await run_in_threadpool(facade.jobs.set_paused, jid, body["paused"])
                text = "Завдання на паузі." if body["paused"] else "Завдання ввімкнено."
                facade.journal.add(r.state.actor, "jobs.pause", True, f"Завдання «{job['title']}» " +
                                   ("поставлено на паузу" if body["paused"] else "увімкнено"))
            elif body.get("mode") in ("native", "wintask"):      # AH-177: хто веде завдання — ядро чи Планувальник
                if (no := local_only(r)) is not None:
                    return no
                await run_in_threadpool(facade.jobs.set_mode, jid, body["mode"])
                text = "Завдання веде ядро Mozok." if body["mode"] == "native" else "Завдання веде Планувальник Windows."
                facade.journal.add(r.state.actor, "jobs.mode", True, f"Завдання «{job['title']}»: " +
                                   ("веде ядро Mozok" if body["mode"] == "native" else "веде Планувальник Windows"))
            else:
                return _Json({"error": "run, paused або mode"}, status_code=400)
        except JobError as e:
            return _Json({"ok": False, "result": str(e)})
        return _Json({"ok": True, "result": text, "jobs": await run_in_threadpool(facade.jobs.list)})

    # ---- AH-177: життєвий цикл під оболонкою Mozok і постійні служби ----
    async def activity_get(r):
        out = await run_in_threadpool(facade.lifecycle.activity)
        if level_of(r) != "full" and isinstance(out.get("busy"), list):      # що зайнято — видно, назви розмов і сесій — ні
            names = {"chat": "Розмова з агентом", "terminal": "Термінал агента"}
            out = dict(out, busy=[dict(b, title=names[b["kind"]]) if b.get("kind") in names else b for b in out["busy"]])
        return _Json(out)

    async def hold_set(r):
        """{"minutes": N} — пауза всього на N хвилин; 0 — зняти."""
        try:
            minutes = (await r.json()).get("minutes")
        except ValueError:
            minutes = None
        if not isinstance(minutes, (int, float)) or isinstance(minutes, bool) or not 0 <= minutes <= 1440:
            return _Json({"error": "minutes: 0…1440"}, status_code=400)
        await run_in_threadpool(facade.lifecycle.set_hold, minutes)
        facade.journal.add(r.state.actor, "core.hold", True,
                           f"Пауза всього на {int(minutes)} хв" if minutes else "Паузу всього знято")
        return _Json(await run_in_threadpool(facade.lifecycle.activity))

    async def boot_get(_r):
        """Мітка цього запуску ядра: вікно вкладає її в підпис, тож підпис, виданий комусь іншому на цьому
        порту (або до перезапуску), ядро не прийме. signed — чи підпис узагалі потрібен."""
        return _Json({"boot": verifier.boot, "signed": bool(verifier.key) or verifier.shut})

    async def shutdown_post(r):
        """{"deliberate": bool} — ядро коректно завершується за ≤5 с. Лише оболонка на цьому комп'ютері."""
        try:
            deliberate = bool((await r.json()).get("deliberate"))
        except ValueError:
            deliberate = False
        # Перезапуск ядра приймається за самим токеном: те саме вміє будь-яка програма користувача, зупинивши
        # процес, а сесіям розробки потрібен чемний перезапуск після правок. Зупинити ядро зовсім — лише з підписом.
        # З браузера (туди пускає лише власника з PIN-ом) — тільки перезапуск: зупинене звідти вже не запустити.
        if lan and deliberate:
            return _Json({"error": "Зупинити Mozok можна лише на сервері: sudo systemctl stop mozok."}, status_code=400)
        window = lan or await owner_ok(r)
        if deliberate and not window:
            return _Json({"error": i18n.tr(OWNER_ONLY, lang_of(r)), "code": "owner_key"}, status_code=403)
        facade.journal.add(r.state.actor if window else "token", "core.shutdown", True,
                           "Вихід із Mozok: ядро зупинено свідомо" if deliberate else
                           "Перезапуск ядра з пристрою власника" if lan else "Оболонка перезапускає ядро" if window else "Перезапуск ядра на запит із токеном із файлу, не з вікна")
        facade.lifecycle.shutdown(deliberate)
        return _Json({"ok": True})

    def _services():
        return {"services": [dict(j, enabled=j["kind"] == "service" and not j["paused"])
                             for j in facade.jobs.list() if j.get("mode") is not None and j["category"] == "service"]}

    async def services_get(_r):
        return _Json(await run_in_threadpool(_services))

    async def services_post(r):
        """{"id": …, "op": "start" | "stop" | "restart"} — для служб, які веде ядро."""
        from ..jobs import JobError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        sid, op = str(body.get("id") or ""), body.get("op")
        job = next((j for j in facade.jobs.list() if j["id"] == sid and j["kind"] == "service"), None)
        if job is None:
            return _Json({"error": "unknown service"}, status_code=404)
        if op not in ("start", "stop", "restart"):
            return _Json({"error": "op: start, stop або restart"}, status_code=400)
        try:
            if op == "restart":
                text = await run_in_threadpool(facade.jobs.run_now, sid)
            else:
                await run_in_threadpool(facade.jobs.set_paused, sid, op == "stop")
                text = "Службу зупинено." if op == "stop" else "Службу ввімкнено."
            facade.journal.add(r.state.actor, "services." + op, True, f"Служба «{job['title']}»: " +
                               {"start": "увімкнено", "stop": "зупинено", "restart": "перезапущено"}[op])
        except JobError as e:
            return _Json({"ok": False, "result": str(e)})
        return _Json(dict(await run_in_threadpool(_services), ok=True, result=text))

    async def job_log(r):
        try:
            text = await run_in_threadpool(facade.jobs.log_tail, r.path_params["job_id"],
                                           min(_num(r.query_params.get("lines"), 200), 1000))
        except KeyError:
            return _Json({"error": "unknown job"}, status_code=404)
        # Перекладаємо лише своє: заголовок запуску — в усіх, рядки — тільки в журналах копій. Вивід чужих скриптів лишається дослівно.
        lang, copies = lang_of(r), getattr(facade, "backups", None)
        ours = copies is not None and any(b["job"] == r.path_params["job_id"] for b in copies.targets)
        one = lambda x: i18n.tr_log(x, lang) if ours and not x.startswith("---") else i18n.tr_run(x, lang)
        return _Json({"log": "\n".join(map(one, text.split("\n"))) if text else text})

    async def telegram_get(_r):
        return _Json(await run_in_threadpool(facade.telegram.describe))

    async def telegram_set(r):
        from ..telegram import TelegramError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        tg = facade.telegram
        try:
            if body.get("reset"):
                out = await run_in_threadpool(tg.clear)
                facade.journal.add(r.state.actor, "notifications.telegram", True, "Налаштування Telegram із застосунку прибрано")
            else:
                token, chat, route = (body.get(k) or None for k in ("token", "chat_id", "route"))
                if not (token or chat or route):
                    return _Json({"error": "нічого міняти"}, status_code=400)
                out = await run_in_threadpool(tg.save, token, chat, route)
                what = [n for n, v in (("токен", token), ("чат", chat), ("маршрут", route)) if v]
                facade.journal.add(r.state.actor, "notifications.telegram", True, "Змінено: " + ", ".join(what))
        except TelegramError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(out)

    async def events(ws):
        """Живий канал: повний стан одразу й далі щоразу, коли він змінився."""
        if lan:      # походження й адресу вже перевірив _LanGuard
            if session_of(ws) is None:
                await ws.close(code=4401)
                return
        elif not authed(ws) or (ws.headers.get("origin") and ws.headers["origin"] not in ORIGINS):
            await ws.close(code=4401)
            return
        await g.greet(ws)
        lang = lang_of(ws)
        last, sent, level = None, 0.0, None
        clock = asyncio.get_running_loop().time
        try:
            while True:
                sess = session_of(ws) if lan else None
                if lan and sess is None:      # сеанс відкликано або доступ вимкнено
                    await ws.close(code=4401)
                    return
                if sess is not None and sess["level"] == "ask":      # сторінки такий пристрій не має (AH-325); у нього /ha/events
                    await ws.close(code=4403)
                    return
                if sess is not None and sess["level"] != level:      # рівень змінив власник: сторінка одразу ховає чи показує кнопки
                    level = sess["level"]
                    await ws.send_text(json.dumps({"type": "me", "level": level}))
                st = i18n.localize(state_mod.trim(state_mod.build(facade), sess["level"] if sess else "full"), lang)
                at = st.pop("at")
                key = json.dumps(st, sort_keys=True, ensure_ascii=False)
                if key != last:
                    last = key
                    await ws.send_text(safe_json.dumps({"type": "state", "state": dict(st, at=at)}).decode())
                    sent = clock()
                elif clock() - sent >= PING_SEC:
                    await ws.send_text('{"type": "ping"}')
                    sent = clock()
                try:      # клієнт нічого не шле; читання лише щоб помітити розрив
                    await asyncio.wait_for(ws.receive_text(), timeout=PUSH_SEC)
                except asyncio.TimeoutError:
                    pass
                if lan and session_of(ws) is None:      # сеанс відкликано або доступ вимкнено
                    await ws.close(code=4401)
                    return
        except (WebSocketDisconnect, RuntimeError):
            pass

    async def vitals_get(_r):
        return _Json(await run_in_threadpool(facade.vitals.describe))

    return [
        Route("/api/v1/state", v1(get_state)),
        Route("/api/v1/boot", v1(boot_get)),
        Route("/api/v1/actions", v1(get_actions)),
        Route("/api/v1/actions/{action_id}/run", v1(run_action, "act"), methods=["POST"]),
        Route("/api/v1/journal", v1(get_journal)),
        Route("/api/v1/unknown", v1(unknown_done, "act"), methods=["POST"]),
        Route("/api/v1/incidents", v1(incidents_get)),
        Route("/api/v1/notifications/mute", v1(set_mute, "act"), methods=["POST"]),
        Route("/api/v1/jobs", v1(jobs_get)),
        Route("/api/v1/jobs/{job_id}", v1(job_post, "act"), methods=["POST"]),
        Route("/api/v1/jobs/{job_id}/log", v1(job_log)),
        Route("/api/v1/activity", v1(activity_get), methods=["GET"]),                 # AH-177
        Route("/api/v1/hold", v1(hold_set, "act"), methods=["POST"]),
        Route("/api/v1/shutdown", v1(shutdown_post, "local", unsigned=True), methods=["POST"]),
        Route("/api/v1/services", v1(services_get), methods=["GET"]),
        Route("/api/v1/services", v1(services_post, "act"), methods=["POST"]),
        Route("/api/v1/checks", v1(checks_get)),
        Route("/api/v1/checks/{check_id}", v1(check_set, "act"), methods=["POST"]),
        Route("/api/v1/notifications/telegram", v1(telegram_get, "local"), methods=["GET"]),
        Route("/api/v1/notifications/telegram", v1(telegram_set, "local"), methods=["POST"]),
        Route("/api/v1/vitals", v1(vitals_get), methods=["GET"]),
        WebSocketRoute("/api/v1/events", events),
    ]

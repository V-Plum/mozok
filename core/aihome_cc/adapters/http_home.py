"""Home Assistant: під'єднання, оновлення, перезапуски, журнал змін, здоров'я пристроїв, небезпечні сутності."""
from __future__ import annotations
import threading

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import home as home_mod, i18n
from ..facade import ServiceFacade
from ..home import link
from .http_base import FULL_ONLY, VIEW_ONLY, _Json


def routes(facade: ServiceFacade, g) -> list:
    _body, _chat_err, deny, features, lan, lang_of = g._body, g._chat_err, g.deny, g.features, g.lan, g.lang_of
    level_of, v1 = g.level_of, g.v1

    # ---- оновлення Home Assistant: перелік і примітки (лише читання) ----
    review_lock = threading.Lock()

    def _updates(refresh: bool = False) -> dict:
        d = facade.updates.describe(refresh)
        return facade.reviews.attach(d) if getattr(facade, "reviews", None) is not None else d

    async def updates_get(r):
        return _Json(await run_in_threadpool(_updates, r.query_params.get("refresh") == "1"))

    async def updates_review(r):
        """«Розібрати агентом» (AH-249): {"id": update.…} → розмова з довідкою про оновлення й проханням оцінити його.
        Друге натискання на тій самій версії відкриває ту саму розмову."""
        from ..agents import AgentError
        from .. import update_review as review
        try:
            body = await r.json()
        except ValueError:
            body = {}
        entity = body.get("id") if isinstance(body, dict) else None
        lang = lang_of(r)

        def go():
            item = review.find(facade, entity)
            about = review.key(item)
            have = lambda: next((c for c in list(facade.chats.chats.values()) if c.meta.get("about") == about), None)
            with review_lock:
                old = have()
            if old is not None:                                   # розмова вже є: приміток з мережі не чекаємо
                return old, False
            _, title, context, ask = review.build(facade, entity, lang, item=item)       # мережа — поза замком
            with review_lock:                                     # створення й перше повідомлення разом: друге натискання
                old = have()                                      # не отримає розмову, яку перше ще може закрити
                if old is not None:
                    return old, False
                chat = facade.chats.create(title, "", "", "", "manual", None, True, about=about, spare=1)
                try:
                    chat.send(ask, r.state.actor, context=context)
                except Exception:
                    try:
                        facade.chats.close(chat.meta["id"])      # розмова без питання нікому не потрібна
                    except Exception:                             # noqa: BLE001
                        pass
                    raise
            return chat, True
        try:
            chat, new = await run_in_threadpool(go)
        except (review.ReviewError, AgentError) as e:
            return _chat_err(e)
        if new:
            facade.journal.add(r.state.actor, "updates.review", True, f"Агентові доручено розібрати оновлення: «{chat.meta['title']}»")
        return _Json(dict(await run_in_threadpool(_updates), opened=chat.meta["id"]))

    async def updates_notes(r):
        from ..updates import UpdatesError
        try:
            text = await run_in_threadpool(facade.updates.notes, r.query_params.get("entity", ""))
        except KeyError:
            return _Json({"error": "unknown entity"}, status_code=404)
        except UpdatesError as e:
            return _Json({"error": str(e)}, status_code=502)
        return _Json({"notes": text})

    # ---- контрольовані оновлення й перезапуски Home Assistant ----
    async def ops_get(_r):
        return _Json(await run_in_threadpool(facade.ops.describe))

    async def ops_targets(r):
        from ..ha_ops import OpsError
        try:
            return _Json(await run_in_threadpool(facade.ops.targets, r.query_params.get("refresh") == "1"))
        except OpsError as e:
            return _Json({"error": str(e)}, status_code=502)

    async def ops_start(r):
        """{"update": "update.…", "to": версія з плану, який бачила людина} або {"restart": "core|host|addon|entry|pc", "target": "…"}.
        Як питати людину, каже план (`ask`, AH-242): "none" — лагодження, починається одразу ("start": true); "click" — "confirmed": true;
        "type" — "confirm" = назва цілі, введена людиною (перезавантаження машини). Однаково у вікні й у під'єднаному
        пристрої з правом дій. Без потрібного підтвердження повертає 409 з планом — його показує діалог."""
        from ..ha_ops import OpsError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        try:
            if isinstance(body.get("update"), str):
                plan = await run_in_threadpool(facade.ops.plan_update, body["update"])
            elif isinstance(body.get("restart"), str):
                plan = await run_in_threadpool(facade.ops.plan_restart, body["restart"], str(body.get("target") or ""))
            else:
                return _Json({"error": "update або restart"}, status_code=400)
            if lan and plan["kind"] == "pc":      # для людини за іншим комп'ютером «цей» — не той, що перезавантажиться
                plan = {**plan, "title": "Перезапустити комп'ютер із Mozok", "target": "комп'ютер із Mozok", "name": "комп'ютер із Mozok"}
            ask = plan.get("ask") or ("type" if plan["risk"] == "dangerous" else "click")      # плану без поля не довіряємо на «без запитання»
            if ask == "type":
                # назву цілі людина бачить мовою інтерфейсу (AH-171) — приймається і вона, і українська
                if body.get("confirm") not in (plan["target"], i18n.tr(plan["target"], lang_of(r))):
                    return _Json({"error": "потрібне підтвердження", "needs_confirmation": True, "plan": plan}, status_code=409)
            elif ask != "none" and body.get("confirmed") is not True:
                return _Json({"error": "потрібне підтвердження", "needs_confirmation": True, "plan": plan}, status_code=409)
            elif ask == "none" and body.get("start") is not True and body.get("confirmed") is not True:
                # без явного «починай» це лише запит плану: стара сторінка проти нового ядра нічого не запустить ненароком
                return _Json({"error": "потрібне підтвердження", "needs_confirmation": True, "plan": plan}, status_code=409)
            if plan.get("to") != body.get("to"):      # людина погодилась на версію, яку бачила; стара сторінка її не називає (AH-340)
                return _Json({"error": f"Версія змінилась: тепер доступна {plan.get('to')}. Підтвердьте ще раз.", "needs_confirmation": True, "plan": plan}, status_code=409)
            await run_in_threadpool(facade.ops.start, plan, r.state.actor)
        except OpsError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(await run_in_threadpool(facade.ops.describe))

    async def home_get(_r):
        return _Json({**await run_in_threadpool(link.describe), "features": await run_in_threadpool(features)})

    async def home_find(_r):
        return _Json({"found": await run_in_threadpool(home_mod.find)})

    async def home_connect(r):
        """{"url", "token"?} — токен приймається лише з вікна застосунку, іде в сховище Windows і назад не повертається."""
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        try:
            if body.get("forget") is True:
                await run_in_threadpool(ha_login.cancel)
                await run_in_threadpool(link.forget)
                facade.journal.add(r.state.actor, "home.connect", True, "Home Assistant від'єднано")
            else:
                await run_in_threadpool(ha_login.cancel)
                info = await run_in_threadpool(link.connect, str(body.get("url") or ""), body.get("token") if isinstance(body.get("token"), str) else None)
                facade.journal.add(r.state.actor, "home.connect", True, f"Під'єднано Home Assistant {info['version']}")
                facade.run_engine_now("watchdog")
        except home_mod.HomeError as e:
            return _Json({"error": str(e)}, status_code=400)
        return await home_get(r)

    from ..ha_login import Login

    def _logged_in(actor: str, info: dict) -> None:
        facade.journal.add(actor, "home.connect", True, f"Під'єднано Home Assistant {info['version']}")
        facade.run_engine_now("watchdog")
    ha_login = Login(link, done=_logged_in)

    async def home_login(r):
        """{"url"} — відкрити вхід у браузері цього комп'ютера; {"cancel": true} — більше не чекати. GET — як справи."""
        if r.method == "GET":
            return _Json(ha_login.status())
        body = await _body(r)
        if body.get("cancel") is True:
            await run_in_threadpool(ha_login.cancel)
            return _Json(ha_login.status())
        if lan:                                        # сторінка входу відкрилась би на сервері, а не в того, хто питає
            return _Json({"error": "Вхід через браузер працює лише у вікні застосунку. Тут вставте токен доступу Home Assistant."}, status_code=400)
        try:
            return _Json(await run_in_threadpool(ha_login.start, str(body.get("url") or ""), lang_of(r), r.state.actor))
        except home_mod.HomeError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def ha_changes_get(r):
        """Зміни автоматизацій, скриптів і сцен (AH-205); ?id= — одна зміна з текстом і тим, що зробить повернення."""
        from ..ha_changes import ChangesError
        if level_of(r) == "view":                       # тексти автоматизацій — не для пристрою «лише перегляд»
            return deny(i18n.tr(VIEW_ONLY, lang_of(r)), "view_only")
        log = getattr(facade, "ha_changes", None)
        if log is None:
            return _Json({"items": [], "more": 0, "since": None, "at": None, "ready": False, "error": ""})
        try:
            if r.query_params.get("id"):
                got = await run_in_threadpool(log.detail, r.query_params["id"])
                return JSONResponse(dict(got, why=i18n.tr(got["why"], lang_of(r))))      # самі тексти автоматизацій не перекладаємо
            return _Json(await run_in_threadpool(log.describe, (r.query_params.get("q") or "")[:80]))
        except ChangesError as e:
            return _Json({"error": str(e)}, status_code=404)

    async def ha_changes_restore(r):
        """{"id", "base"}: повернути текст, яким він був до цієї зміни. Рішення людини; агентам недоступне."""
        from ..ha_changes import ChangesError
        from ..ha_tools import HaToolError
        b = await _body(r)
        try:
            text = await run_in_threadpool(facade.ha_changes.restore, str(b.get("id") or ""), str(b.get("base") or ""), r.state.actor)
        except (ChangesError, HaToolError) as e:
            return _Json({"error": str(e)}, status_code=409)
        return _Json(dict(await run_in_threadpool(facade.ha_changes.describe), result=text))

    async def device_health_get(_r):
        """Здоров'я пристроїв (AH-208): батарейки з прогнозом, хто замовк, слабкі ланки Zigbee, що купити."""
        dev = getattr(facade, "device_health", None)
        return _Json(await run_in_threadpool(dev.describe) if dev else {"batteries": [], "silent": [], "links": [], "buy": [], "muted": [], "gaps": [], "at": None})

    async def device_health_set(r):
        """{"device", "type": "2×AAA"} — які батарейки; {"device", "charge": bool} — вбудований акумулятор, його заряджають; {"device", "muted": bool} — не нагадувати про пристрій. Рішення людини."""
        from ..device_health import DeviceError
        b = await _body(r)
        try:
            return _Json(await run_in_threadpool(facade.device_health.set, str(b.get("device") or ""), r.state.actor,
                                                 b["type"] if isinstance(b.get("type"), str) else None, b["muted"] if isinstance(b.get("muted"), bool) else None,
                                                 b["charge"] if isinstance(b.get("charge"), bool) else None))
        except DeviceError as e:
            return _Json({"error": str(e)}, status_code=400)

    # ---- що небезпечно вмикати (AH-256): список змінює лише людина; інструмента для агентів немає ----
    async def protect_get(_r):
        return _Json(await run_in_threadpool(facade.protect.describe))

    async def protect_set(r):
        """{"protect": [id або шаблон…], "release": [запис списку…], "repair": true?} — відмітити й зняти; щоразу позначає
        перегляд. repair — явна згода почати список заново, коли його файл не читається."""
        from ..protect import ProtectError
        b = await _body(r)
        if (b.get("release") or b.get("repair")) and level_of(r) != "full":      # зняти захист чи прийняти змінений список — розширити агентам права
            return deny(i18n.tr(FULL_ONLY, lang_of(r)), "full_only")

        def go():
            was_gone = facade.protect.vanished
            res = facade.protect.save(b.get("protect", []), b.get("release", []), r.state.actor, repair=b.get("repair") is True,
                                      digest=b.get("digest") if isinstance(b.get("digest"), str) else None)
            if res.get("accepted"):
                facade.journal.add(r.state.actor, "protect.repair", True, "Список захищеного від агентів, змінений не через Mozok, переглянуто й прийнято")
            if res["repaired"]:
                facade.journal.add(r.state.actor, "protect.repair", True, "Список захищеного від агентів почато заново: старий файл зник" if was_gone else
                                   "Список захищеного від агентів почато заново: старий файл не читався"
                                   + (f", його копія — {res['kept']}" if res["kept"] else ", а потім зник"))
            if res["added"]:
                facade.journal.add(r.state.actor, "protect.add", True, "Закрито від агентів: " + ", ".join(res["added"][:20])
                                   + (f" і ще {len(res['added']) - 20}" if len(res["added"]) > 20 else ""))
            if res["removed"]:
                facade.journal.add(r.state.actor, "protect.release", True, "Знято захист від агентів: " + ", ".join(res["removed"][:20])
                                   + (f" і ще {len(res['removed']) - 20}" if len(res["removed"]) > 20 else ""))
            if not res["added"] and not res["removed"] and not res["repaired"] and not res.get("accepted"):
                facade.journal.add(r.state.actor, "protect.review", True, "Список захищеного від агентів переглянуто без змін")
            return facade.protect.describe()
        try:
            return _Json(await run_in_threadpool(go))
        except ProtectError as e:
            return _Json({"error": str(e)}, status_code=400)

    return [
        Route("/api/v1/ops", v1(ops_get), methods=["GET"]),
        Route("/api/v1/ops/targets", v1(ops_targets), methods=["GET"]),
        Route("/api/v1/ops", v1(ops_start, "act"), methods=["POST"]),
        Route("/api/v1/home", v1(home_get), methods=["GET"]),
        Route("/api/v1/home/find", v1(home_find, "local"), methods=["POST"]),
        Route("/api/v1/home", v1(home_connect, "local"), methods=["POST"]),
        Route("/api/v1/home/login", v1(home_login, "local"), methods=["GET", "POST"]),
        Route("/api/v1/protect", v1(protect_get), methods=["GET"]),
        Route("/api/v1/protect", v1(protect_set, "act"), methods=["POST"]),
        Route("/api/v1/ha/changes", v1(ha_changes_get), methods=["GET"]),
        Route("/api/v1/ha/changes/restore", v1(ha_changes_restore, "act"), methods=["POST"]),
        Route("/api/v1/devices", v1(device_health_get), methods=["GET"]),
        Route("/api/v1/devices", v1(device_health_set, "act"), methods=["POST"]),
        Route("/api/v1/updates", v1(updates_get), methods=["GET"]),
        Route("/api/v1/updates/notes", v1(updates_notes), methods=["GET"]),
        Route("/api/v1/updates/review", v1(updates_review, "agents"), methods=["POST"]),      # розбір приміток запускає хід агента
    ]

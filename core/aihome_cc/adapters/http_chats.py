"""Розмови з агентом у власній оболонці (AH-174) і доручення."""
from __future__ import annotations
import asyncio
import threading
from functools import partial

from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from .. import chat_rules, chat_text, chats as chats_mod, i18n, safe_json
from ..facade import ServiceFacade
from .http_base import _Json, _num


def routes(facade: ServiceFacade, g) -> list:
    _chat_err, lan, lang_of, v1 = g._chat_err, g.lan, g.lang_of, g.v1

    # ---- розмови з агентом у власній оболонці (AH-174) ----
    # довге опитування й очікування відповіді власника тримають потік — окремий пул, щоб не голодували решта запитів
    import concurrent.futures
    chat_pool = concurrent.futures.ThreadPoolExecutor(max_workers=64, thread_name_prefix="chat-wait")

    def _in_chat_pool(fn, *a):
        return asyncio.get_running_loop().run_in_executor(chat_pool, fn, *a)

    async def errands_get(_r):
        return _Json(await run_in_threadpool(facade.errands.describe))

    async def errands_post(r):
        """{"save": {...}} | {"remove": id} | {"pause": {"id", "paused"}} | {"run": id} — доручення агентам (AH-203)."""
        from ..agents import AgentError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        er, who = facade.errands, r.state.actor
        if not isinstance(body, dict):
            body = {}
        try:
            if isinstance(body.get("save"), dict):
                row = await run_in_threadpool(er.save, body["save"], who)
                facade.journal.add(who, "errand.save", True, f"Доручення «{row['title']}»: збережено ({er.when(row)})"
                                   + (" · дозволи без запиту скинуто, бо змінилась задача" if row.get("allow_reset") else ""))
            elif body.get("remove"):
                title = await run_in_threadpool(er.remove, str(body["remove"]))
                facade.journal.add(who, "errand.remove", True, f"Доручення «{title}»: видалено")
            elif isinstance(body.get("pause"), dict) and isinstance(body["pause"].get("paused"), bool):
                title = await run_in_threadpool(er.set_paused, str(body["pause"].get("id") or ""), body["pause"]["paused"])
                facade.journal.add(who, "errand.pause", True, f"Доручення «{title}»: " + ("на паузі" if body["pause"]["paused"] else "знято з паузи"))
            elif isinstance(body.get("forget"), dict):       # зняти сталий дозвіл доручення (AH-295)
                tool = str(body["forget"].get("tool") or "")
                title = await run_in_threadpool(er.forget, str(body["forget"].get("id") or ""), tool)
                facade.journal.add(who, "errand.allow", True, f"Доручення «{title}»: дозвіл на {chat_rules.short(tool)} без запиту знято")
            elif isinstance(body.get("policy"), str):        # дозвіл у розмові доручення: на всі запуски чи на один
                value = await run_in_threadpool(er.set_policy, body["policy"])
                facade.journal.add(who, "errand.policy", True, "Доручення: дозвіл, даний у розмові, діє в усіх наступних запусках" if value == "errand"
                                   else "Доручення: дозвіл, даний у розмові, діє лише в цьому запуску; запам'ятані дозволи скинуто")
            elif body.get("run"):
                got = await run_in_threadpool(er.run_now, str(body["run"]), who)
                return _Json(dict(await run_in_threadpool(er.describe), opened=got["chat"]))
            else:
                return _Json({"error": "Невідома дія."}, status_code=400)
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(await run_in_threadpool(er.describe))

    async def mentions_get(r):
        """?q=текст після @ [&chat=id] — підказки згадок (AH-226): сутності дому й файли робочої теки розмови. Лише назви.
        Право «дії»: пристрій лише для перегляду агентові не пише, тож і назви файлів теки йому ні до чого."""
        from .. import mentions
        chat = facade.chats.chats.get(r.query_params.get("chat") or "") if facade.chats else None
        cwd, how = chat.meta.get("cwd") if chat is not None else "", {}
        if cwd and facade.chats.place is not None:      # агенти живуть окремо: їхні теки обходить їхня служба (AH-329)
            from ..agent_place import files
            how["names"] = partial(files.names, facade.chats.place)
        return _Json(await run_in_threadpool(partial(mentions.search, r.query_params.get("q") or "", cwd or "", **how)))

    async def chats_get(_r):
        return _Json(await run_in_threadpool(facade.chats.describe))

    async def chats_new(r):
        from ..agents import AgentError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        try:
            chat = await run_in_threadpool(
                facade.chats.create, str(body.get("title") or ""), str(body.get("cwd") or ""),
                str(body.get("model") or ""), str(body.get("effort") or ""), str(body.get("mode") or ""), body.get("budget"), body.get("snapshot") is True,
                provider=str(body.get("provider") or ""), role=str(body.get("role") or ""))
        except AgentError as e:
            return _chat_err(e)
        facade.journal.add(r.state.actor, "chats.open", True, f"Відкрито розмову «{chat.meta['title']}»")
        return _Json(dict(await run_in_threadpool(facade.chats.describe), opened=chat.meta["id"]))

    about_lock = threading.Lock()

    async def chats_about(r):
        """«Спитати агента про це» (AH-212): {"kind": alert|group|journal, "id"} → нова розмова з довідкою від ядра й першим питанням."""
        from ..agents import AgentError
        from .. import ask_about
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        kind, ref = body.get("kind"), body.get("id")
        if not isinstance(kind, str) or not isinstance(ref, (str, int, float)) or isinstance(ref, bool):
            return _Json({"error": "Про це агента спитати не можна."}, status_code=400)

        lang = lang_of(r)

        def go():
            title, context, ask = ask_about.build(facade, kind, ref, lang)
            about = ask_about.key(kind, ref)
            with about_lock:                                      # два натискання поспіль — одна розмова
                old = next((c for c in list(facade.chats.chats.values()) if c.meta.get("about") == about), None)
                if old is not None:
                    return old, False
                chat = facade.chats.create(title, "", "", "", "manual", None, True, about=about, spare=1)
            try:
                chat.send(ask, r.state.actor, context=context)
            except Exception:
                try:
                    facade.chats.close(chat.meta["id"])          # розмова без питання нікому не потрібна
                except Exception:                                 # noqa: BLE001
                    pass
                raise
            return chat, True
        try:
            chat, new = await run_in_threadpool(go)
        except (ask_about.AboutError, AgentError) as e:
            return _chat_err(e)
        if new:
            facade.journal.add(r.state.actor, "chats.about", True, f"Відкрито розмову «{chat.meta['title']}»")
        return _Json(dict(await run_in_threadpool(facade.chats.describe), opened=chat.meta["id"]))

    async def chats_search(r):
        """Пошук у словах людини й агента в усіх розмовах (AH-228)."""
        return _Json({"found": await run_in_threadpool(chat_text.search, list(facade.chats.chats.values()), r.query_params.get("q") or "")})

    async def chat_export(r):
        """Розмова як Markdown; секрети приховано ще тут, тож до сторінки вони не доходять (AH-228)."""
        from ..agents import AgentError
        try:
            chat = facade.chats.get(r.path_params["chat_id"])
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=404)
        lang = lang_of(r)
        return _Json(await run_in_threadpool(lambda: chat_text.to_markdown(chat, chat_text.known_secrets(facade), lang)))

    async def chat_view(r):
        from ..agents import AgentError
        try:
            chat = facade.chats.get(r.path_params["chat_id"])
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=404)
        after, rev = _num(r.query_params.get("after"), 0), r.query_params.get("rev")
        wait = min(25.0, max(0.0, float(_num(r.query_params.get("wait"), 0))))
        if wait and rev is not None:
            return _Json(await _in_chat_pool(chat.wait, int(after), int(_num(rev, -1)), wait))
        return _Json(chat.view(int(after)))

    async def chat_post(r):
        from ..agents import AgentError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        reg, cid, who = facade.chats, r.path_params["chat_id"], r.state.actor
        try:
            chat = reg.get(cid)
            if "send" in body:
                files = body.get("files") if isinstance(body.get("files"), list) else None
                await run_in_threadpool(chat.send, str(body.get("send") or ""), who, files)
            elif body.get("interrupt"):
                await run_in_threadpool(chat.interrupt, "Хід перервано власником.")
            elif isinstance(body.get("answer"), dict):
                a = body["answer"]
                mins = None if a.get("always") else chats_mod.rule_minutes(a.get("minutes"))
                was_plan = bool((chat.pending.get(str(a.get("req") or "")) or {}).get("plan"))
                rule = chat.answer(str(a.get("req") or ""), bool(a.get("allow")), str(a.get("message") or ""), who, bool(a.get("always")),
                                   a.get("answers"), mins)
                if was_plan:                # AH-223: рішення про план — у журналі дій
                    facade.journal.add(who, "chats.plan", True, f"Розмова «{chat.meta['title']}»: план агента "
                                       + ("затверджено" if a.get("allow") else "повернено на доопрацювання"))
                if rule:                    # AH-176: «завжди дозволяти» — правило в межах цієї розмови; AH-240: на час
                    facade.journal.add(who, "chats.rule", True, f"Розмова «{chat.meta['title']}»: "
                                       + (f"дозволяти {rule} без запиту {mins} хв" if mins else f"завжди дозволяти {chat_rules.short(rule)}"))
            elif "seen" in body:
                await run_in_threadpool(chat.mark_seen, int(_num(body.get("seen"), 0)))
            elif isinstance(body.get("undo"), dict):            # AH-225: скасувати правки файлів від повідомлення
                seq = int(_num(body["undo"].get("seq"), 0))
                if body["undo"].get("apply") is True:
                    done = await run_in_threadpool(chat.undo, seq, who, body["undo"].get("plan"))
                    facade.journal.add(who, "chats.undo", True, f"Розмова «{chat.meta['title']}»: скасовано правки файлів — повернуто {len(done['restored'])}, "
                                       f"прибрано створених {len(done['deleted'])}, лишилось як є {len(done['skipped'])}")
                    return _Json(dict(chat.view(int(_num(body.get("after"), 0))), undone=i18n.localize(done, lang_of(r))))
                plan = await run_in_threadpool(chat.undo_plan, seq)
                return _Json(dict(chat.view(int(_num(body.get("after"), 0))), undo=i18n.localize(plan, lang_of(r))))
            elif "branch" in body:                              # AH-225: нова розмова з переказом цієї до обраного повідомлення
                new = await run_in_threadpool(reg.branch, cid, int(_num(body.get("branch"), 0)))
                facade.journal.add(who, "chats.branch", True, f"Розмова «{chat.meta['title']}»: відгалужено нову розмову")
                return _Json(dict(await run_in_threadpool(reg.describe), opened=new.meta["id"]))
            elif "confirm" in body:                             # AH-326: роль не підтверджено печаткою — це робить людина
                if await run_in_threadpool(reg.confirm_role, cid, str(body["confirm"] or "")):
                    facade.journal.add(who, "chats.role", True, f"Розмова «{chat.meta['title']}»: роль підтверджено")
            elif body.get("forget"):
                if chat.forget(str(body["forget"]), who):
                    facade.journal.add(who, "chats.rule", True, f"Розмова «{chat.meta['title']}»: знято правило для {chat_rules.short(str(body['forget']))}")
            elif body.get("close"):
                title = await run_in_threadpool(reg.close, cid)
                facade.journal.add(who, "chats.close", True, f"Закрито розмову «{title}»")
                return _Json(await run_in_threadpool(reg.describe))
            elif isinstance(body.get("options"), dict):
                o = body["options"]
                changed = await run_in_threadpool(reg.set_options, cid, o.get("title"), o.get("model"), o.get("effort"), o.get("mode"), o.get("budget"))
                if set(changed) - {"title"}:
                    facade.journal.add(who, "chats.options", True, f"Розмова «{chat.meta['title']}»: змінено {', '.join(changed)}")
            else:
                return _Json({"error": "Невідома дія."}, status_code=400)
        except AgentError as e:
            return _chat_err(e)
        return _Json(chat.view(int(_num(body.get("after"), 0))))

    async def chat_file(r):
        """Вкладення розмови для мініатюри в стрічці (AH-176): лише зображення, лише з теки цієї розмови."""
        from starlette.responses import FileResponse
        from ..agents import AgentError
        from ..chats import IMAGE_EXT
        try:
            path = facade.chats.get(r.path_params["chat_id"]).file_path(r.path_params["name"])
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=404)
        kind = IMAGE_EXT.get(path.suffix.lower())
        if not kind:
            return _Json({"error": "Це вкладення не зображення."}, status_code=415)
        return FileResponse(path, media_type=kind, headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})

    async def chat_permission(r):
        """Місток дозволів (`chat_perm.py`): питає сам Claude Code, відповідає власник карткою. Ключ — лише цієї розмови."""
        if lan:
            return _Json({"error": "not found"}, status_code=404)
        chat = facade.chats.by_key(r.path_params["chat_id"], r.headers.get("x-mozok-chat-key", ""))
        if chat is None:
            return _Json({"error": "unauthorized"}, status_code=401)
        try:
            body = safe_json.loads(await r.body())      # пише агент (AH-321)
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        return _Json(await _in_chat_pool(chat.ask_from_cli, str(body.get("tool") or ""), body.get("input"), body.get("tool_id")))

    async def chats_provider(r):
        """Хто відповідає, коли агента не названо (AH-345): {"provider": "" | "claude" | "codex"}; порожньо — вибирає Mozok."""
        from ..agents import AgentError
        from ..setup_agent import NAMES
        try:
            body = await r.json()
        except ValueError:
            body = {}
        value = body.get("provider") if isinstance(body, dict) else None
        if not isinstance(value, str):
            return _Json({"error": "Невідомий провайдер."}, status_code=400)
        try:
            await run_in_threadpool(facade.chats.choice.set, value)
        except AgentError as e:
            return _chat_err(e)
        facade.journal.add(r.state.actor, "chats.provider", True, "Хто відповідає в нових розмовах: " + NAMES.get(value, "вибирає Mozok"))
        return _Json(await run_in_threadpool(facade.chats.describe))

    return [
        Route("/api/v1/errands", v1(errands_get, "agents-read"), methods=["GET"]),
        Route("/api/v1/errands", v1(errands_post, "agents"), methods=["POST"]),
        Route("/api/v1/chats", v1(chats_get, "agents-read"), methods=["GET"]),
        Route("/api/v1/mentions", v1(mentions_get, "agents"), methods=["GET"]),      # підказка потрібна лише тому, хто може писати агентові
        Route("/api/v1/chats", v1(chats_new, "agents"), methods=["POST"]),
        Route("/api/v1/chats/provider", v1(chats_provider, "agents"), methods=["POST"]),
        Route("/api/v1/chats/about", v1(chats_about, "agents"), methods=["POST"]),
        Route("/api/v1/chats/search", v1(chats_search, "agents-read"), methods=["GET"]),
        Route("/api/v1/chats/{chat_id}/export", v1(chat_export, "agents-read"), methods=["GET"]),
        Route("/api/v1/chats/{chat_id}", v1(chat_view, "agents-read"), methods=["GET"]),
        Route("/api/v1/chats/{chat_id}", v1(chat_post, "agents"), methods=["POST"]),
        Route("/api/v1/chats/{chat_id}/files/{name}", v1(chat_file, "agents-read"), methods=["GET"]),
        Route("/api/v1/chats/{chat_id}/permission", chat_permission, methods=["POST"]),
    ]

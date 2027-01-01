"""Налаштування: майстер першого запуску (AH-183), профіль дому, плагіни (AH-159), голос (AH-196)."""
from __future__ import annotations
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response
from starlette.routing import Route

from .. import i18n
from ..facade import ServiceFacade
from .http_base import AGENT_SETUP, _Json, _num, agents_off


def routes(facade: ServiceFacade, g) -> list:
    _body, deny, lan, lang_of, level_of, v1 = g._body, g.deny, g.lan, g.lang_of, g.level_of, g.v1

    async def profile_post(r):
        """Перенесення на інший комп'ютер (AH-218): export — файл під паролем; open — що у файлі; import — прийняти його
        ("rules": true — разом зі сталими дозволами агентам); cancel — передумали до перезапуску."""
        from ..profile import ProfileError
        b, what = await _body(r), r.path_params["what"]
        p = facade.profile
        fn = {"export": lambda: p.export(b.get("password"), r.state.actor), "open": lambda: p.preview(b.get("data"), b.get("password")),
              "import": lambda: p.bring(b.get("data"), b.get("password"), r.state.actor, b.get("rules") is True),
              "cancel": lambda: p.cancel(r.state.actor)}.get(what)
        if fn is None:
            return _Json({"error": "not found"}, status_code=404)
        try:
            return _Json(await run_in_threadpool(fn))
        except ProfileError as e:
            return _Json({"error": str(e)}, status_code=400)

    # ---- голос (AH-196) ----
    async def _voice(fn, *a):
        from ..voice import VoiceError
        try:
            return _Json(await run_in_threadpool(fn, *a))
        except VoiceError as e:
            return _Json({"error": str(e)}, status_code=400)

    def _guest(r) -> str:
        """Сеанс пристрою з рівнем «запитання» (AH-325) або "": його звернення йдуть в окрему розмову (voice_ask.py)."""
        return r.state.session if level_of(r) == "ask" else ""

    async def voice_get(_r):
        return await _voice(facade.voice.describe)

    async def voice_set(r):
        b = await _body(r)
        if "key" in b and (no := g.local_only(r)) is not None:      # ключ сервісу вводить лише власник
            return no
        return await _voice(facade.voice.save, b, "key" in b or not lan)

    async def voice_turn_new(r):
        """Нове звернення: тіло audio/wav (запис) або JSON {text} чи {say}. Параметр device — назва комп'ютера."""
        device = r.query_params.get("device", "")
        if guest := _guest(r):                   # лише текст: розпізнавання й озвучення коштують, а цьому рівню вони не обіцяні
            b = await _body(r)
            return await _voice(lambda: facade.voice.submit(str(b.get("device") or device), r.state.actor, text=str(b.get("text") or ""), speak=False, guest=guest).public())
        if r.headers.get("content-type", "").startswith("audio/"):
            if int(r.headers.get("content-length") or 0) > 4 * 2**20 + 1024:
                return _Json({"error": "Запис задовгий."}, status_code=413)
            raw = await r.body()
            return await _voice(lambda: facade.voice.submit(device, r.state.actor, audio=raw).public())
        b = await _body(r)
        kw = {"say": str(b["say"])} if "say" in b else {"text": str(b.get("text") or "")}
        return await _voice(lambda: facade.voice.submit(str(b.get("device") or device), r.state.actor, speak=b.get("speak") is not False, **kw).public())

    async def voice_turn(r):
        wait = min(25.0, max(0.0, float(_num(r.query_params.get("wait"), 0))))
        return await _voice(facade.voice.turn, r.path_params["turn_id"], r.query_params.get("state"), wait, _guest(r))

    async def voice_audio(r):
        from ..voice import VoiceError
        try:
            raw, kind = facade.voice.audio(r.path_params["turn_id"])
        except VoiceError as e:
            return _Json({"error": str(e)}, status_code=404)
        return Response(raw, media_type=kind, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    async def setup_get(r):
        d = await run_in_threadpool(facade.setup.describe)
        if level_of(r) != "full":            # назви антивірусів, місце на диску й порти — не для пристрою з рівнем «перегляд» чи «дії»
            d = {k: v for k, v in d.items() if k != "preflight"}
        return _Json(g.hide_code(r, d))

    async def setup_post(r):
        """{"action", "params"?} або {"telegram": {…}}. Лише з вікна застосунку: натискання людини — це і є згода."""
        from ..onboarding import ERRORS
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        try:
            if isinstance(body.get("telegram"), dict):
                return _Json(await run_in_threadpool(facade.setup.telegram, body["telegram"], r.state.actor))
            p = body.get("params")
            if not getattr(facade, "agents_on", True) and str(body.get("action") or "") in AGENT_SETUP:
                return deny(i18n.tr(agents_off(facade), lang_of(r)), "agents_off")
            text = await run_in_threadpool(facade.setup.do, str(body.get("action") or ""), p if isinstance(p, dict) else {}, r.state.actor)
        except ERRORS as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json({**await run_in_threadpool(facade.setup.describe), "result": text})

    async def plugins_get(_r):
        return _Json(await run_in_threadpool(facade.plugins.describe))

    async def plugins_reset(r):
        """{"reset": true} — почати перелік увімкнених плагінів заново, коли його файл змінено не через Mozok чи він не читається."""
        from ..plugins import PluginError
        body = await _body(r)
        try:
            if isinstance(body.get("add"), str):         # плагін із каталогу Mozok (AH-189)
                return _Json(await run_in_threadpool(facade.plugins.add, body["add"], r.state.actor))
            if body.get("reset") is not True:
                return _Json({"error": "reset: true або add: id"}, status_code=400)
            return _Json(await run_in_threadpool(facade.plugins.reset, r.state.actor))
        except PluginError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def plugins_set(r):
        from ..plugins import PluginError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        form = isinstance(body, dict) and isinstance(body.get("settings"), dict)
        if not isinstance(body, dict) or form + sum(isinstance(body.get(k), bool) for k in ("enabled", "trusted")) != 1:
            return _Json({"error": "enabled: true або false (або trusted: true чи false, або settings: {…})"}, status_code=400)
        try:
            if form:
                return _Json(await run_in_threadpool(facade.plugins.set_settings, r.path_params["plugin_id"], body["settings"], r.state.actor))
            if isinstance(body.get("trusted"), bool):
                return _Json(await run_in_threadpool(facade.plugins.set_trusted, r.path_params["plugin_id"], body["trusted"], r.state.actor))
            return _Json(await run_in_threadpool(facade.plugins.set_enabled, r.path_params["plugin_id"], body["enabled"], r.state.actor))
        except PluginError as e:
            return _Json({"error": str(e)}, status_code=400)

    return [
        Route("/api/v1/profile/{what}", v1(profile_post, "local"), methods=["POST"]),
        Route("/api/v1/setup", v1(setup_get), methods=["GET"]),
        Route("/api/v1/setup", v1(setup_post, "local"), methods=["POST"]),
        Route("/api/v1/voice", v1(voice_get), methods=["GET"]),
        Route("/api/v1/voice", v1(voice_set, "act"), methods=["POST"]),
        Route("/api/v1/voice/turn", v1(voice_turn_new, "ask"), methods=["POST"]),      # звернення голосом — це хід агента
        Route("/api/v1/voice/turn/{turn_id}", v1(voice_turn, "ask"), methods=["GET"]),
        Route("/api/v1/voice/turn/{turn_id}/audio", v1(voice_audio, "agents"), methods=["GET"]),
        Route("/api/v1/plugins", v1(plugins_get), methods=["GET"]),
        Route("/api/v1/plugins", v1(plugins_reset, "local"), methods=["POST"]),
        Route("/api/v1/plugins/{plugin_id}", v1(plugins_set, "local"), methods=["POST"]),
    ]

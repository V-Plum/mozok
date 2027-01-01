"""Сторінка демо прямо з демо-ядра (AH-299): інтерфейс віддає його власний порт, тож досить браузера.

У справжнього ядра основний порт сторінок не роздає — там вікно застосунку. Тут вікна немає, а порт слухає лише
цей комп'ютер; вхід — за токеном демо-ядра в адресі.
"""
from __future__ import annotations
import pathlib


def web_dir() -> pathlib.Path | None:
    from aihome_cc import paths
    return next((p for p in (paths.CODE / "web", paths.CODE.parent / "app" / "build") if (p / "index.html").is_file()), None)


def address(port: int, token: str, lang: str = "uk") -> str:
    return f"http://127.0.0.1:{port}/?core=http://127.0.0.1:{port}&lang={lang}&token={token}"


def install() -> None:
    """Після решти заступників: разом із HTTP-адаптером завантажується й те, що вони підмінюють."""
    from aihome_cc.adapters import http_api
    from starlette.routing import Mount
    from starlette.staticfiles import StaticFiles
    real = http_api.build_app

    def build_app(facade, token, lan=False, **kw):
        app = real(facade, token, lan=lan, **kw)
        web = None if lan else web_dir()
        if web is not None:
            own = f"http://127.0.0.1:{facade.config.get('http.port')}"      # канал подій приймає лише відомі сторінки; ця — своя
            if own not in http_api.ORIGINS:
                http_api.ORIGINS.append(own)
            app.router.routes.append(Mount("/", StaticFiles(directory=web, html=True)))
            app.add_middleware(http_api._PageHeaders, index=web / "index.html")
        return app
    http_api.build_app = build_app

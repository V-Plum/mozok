"""Вхід у Home Assistant через браузер (AH-217): штатна авторизація застосунків HA (OAuth 2, authorization code).

Mozok відкриває сторінку входу самого Home Assistant. Пароль людина вводить там; сюди повертається одноразовий код на
адресу 127.0.0.1 з випадковим портом, яка слухає лише під час входу. Код міняється на токен оновлення, а той іде у
сховище облікових даних Windows (home.Link.connect_login).
"""
from __future__ import annotations
import base64
import hashlib
import html
import http.server
import secrets
import threading
import time
import urllib.parse

from . import i18n
from .browser import open_page
from .home import HomeError, Link, clean_url, look

LIMIT = 600                         # скільки чекати людину, с
_PAGE = """<!doctype html><html lang="{lang}"><meta charset="utf-8"><title>Mozok</title>
<style>body{{font:18px/1.5 "Segoe UI",sans-serif;display:grid;place-items:center;min-height:90vh;margin:0;padding:0 24px;text-align:center;color-scheme:light dark}}</style>
<p>{text}</p></html>"""


class Login:
    def __init__(self, link: Link, browser=open_page, now=time.time, done=None):
        self.link, self._browser, self._now, self._done = link, browser, now, done
        self._lock = threading.Lock()
        self._run: dict | None = None         # {state, error, open, until, server, key, url, client, lang}

    # ---- для сторінки ----
    def start(self, url: str, lang: str = "uk", actor: str = "") -> dict:
        url = clean_url(url)
        if self.link.fixed(url):
            raise HomeError("Адресу або токен Home Assistant задано змінними середовища (HA_URL, HA_TOKEN): вхід через браузер їх не замінить.")
        look(url)
        self.cancel()
        run = {"state": "waiting", "error": "", "until": self._now() + LIMIT, "key": secrets.token_urlsafe(32), "proof": secrets.token_urlsafe(48), "url": url,
               "lang": "en" if lang == "en" else "uk", "actor": actor}
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler(run))
        srv.daemon_threads = True
        base = f"http://127.0.0.1:{srv.server_port}"
        run.update(server=srv, client=base + "/")
        run["open"] = url + "/auth/authorize?" + urllib.parse.urlencode(
            {"response_type": "code", "client_id": run["client"], "redirect_uri": base + "/callback", "state": run["key"],
             "code_challenge_method": "S256", "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(run["proof"].encode()).digest()).rstrip(b"=").decode()})
        with self._lock:
            old, self._run = self._run, run
        _stop(old)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True, name="ha-login").start()
        t = threading.Timer(LIMIT, self._expire, (run,))
        t.daemon = True
        run["timer"] = t
        t.start()
        try:
            opened = bool(self._browser(run["open"]))
        except Exception:                     # noqa: BLE001 — немає браузера: сторінка покаже посилання
            opened = False
        return {**self.status(), "opened": opened}

    def status(self) -> dict:
        with self._lock:
            r = self._run
            return {"state": r["state"] if r else "none", "error": r["error"] if r else "",
                    **({"open": r["open"], "url": r["url"]} if r and r["state"] == "waiting" else {})}

    def cancel(self) -> None:
        with self.link._change, self._lock:       # вхід, який саме зберігається, або встигне повністю, або не збережеться
            old, self._run = self._run, None
        _stop(old)

    # ---- відповідь браузера ----
    def _current(self, run: dict) -> bool:
        with self._lock:
            return self._run is run

    def _expire(self, run: dict) -> None:
        with self._lock:
            if run["state"] != "waiting":
                return
            run.update(state="error", error="Вхід не завершено за 10 хвилин. Спробуйте ще раз.")
        _stop(run)

    def _finish(self, run: dict, q: dict) -> str | None:
        """Текст для браузера; None — запит не наш."""
        if not secrets.compare_digest(q.get("state", "").encode(), run["key"].encode()):
            return None
        with self._lock:                      # код одноразовий: повторне завантаження сторінки нічого не починає
            if self._run is not run or run["state"] != "waiting":
                return "Цей вхід уже завершено. Поверніться до Mozok."
            run["state"] = "checking"
        info, error = None, "Вхід скасовано."
        if q.get("code"):
            try:
                info, error = self.link.connect_login(run["url"], run["client"], q["code"], run["proof"], lambda: self._current(run)), ""
            except HomeError as e:
                error = str(e)
            except Exception:                 # noqa: BLE001
                error = "Home Assistant не підтвердив вхід. Спробуйте ще раз."
        with self._lock:
            run.update(state="done" if info else "error", error=error)
        if info and self._done:
            self._done(run["actor"], info)
        return "Mozok під'єднано до Home Assistant. Цю вкладку можна закрити." if info else error

    def _handler(self, run: dict):
        login = self

        class H(http.server.BaseHTTPRequestHandler):
            timeout = 15

            def log_message(self, *a):        # в адресі — код входу: у жодний лог
                pass

            def do_GET(self):
                p = urllib.parse.urlsplit(self.path)
                text = login._finish(run, dict(urllib.parse.parse_qsl(p.query))) if p.path == "/callback" else None
                raw = _PAGE.format(lang=run["lang"], text=html.escape(i18n.tr(text, run["lang"]))).encode() if text else b""
                self.send_response(200 if text else 404)
                for k, v in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(raw))), ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                             ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'"), ("Connection", "close")):
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)
                if text and run["state"] in ("done", "error"):
                    threading.Thread(target=_stop, args=(run,), daemon=True).start()
        return H


def _stop(run: dict | None) -> None:
    if not run:
        return
    if run.get("timer"):
        run["timer"].cancel()
    srv = run.pop("server", None)
    if srv:
        srv.shutdown()
        srv.server_close()

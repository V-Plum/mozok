"""Сповіщення на телефон без Telegram (AH-210): Web Push пристроям, під'єднаним до мережевого порту.

Пристрій вмикає їх сам, кнопкою на своїй сторінці: браузер дає адресу в службі сповіщень свого виробника (Google, Apple,
Mozilla, Microsoft) і ключі. Далі ядро:

  * раз на POLL_SEC дивиться, що чекає на людину, — запити дозволу й завершені ходи (те саме, що у «Вхідних»). Нове йде
    через WAIT_SEC і лише якщо досі чекає: на що вже відповіли за комп'ютером, телефон не дзенькає;
  * отримує від нотифікатора кожне сповіщення про дім (уже згруповане, після Mute й інцидентів);
  * шифрує текст ключами пристрою (RFC 8291): служба виробника бачить адресу, час і розмір, але не зміст.

Що саме йде, вирішує рівень пристрою в мить надсилання, тими самими правилами, що й сторінка (state.trim): «перегляд» —
лише проблеми дому; «дії» — ще й запити агентів на схвалення; «повний» — ще й розмови. Відкликаному пристрою, пристрою
з вимкненим доступом чи давно не баченому не йде нічого, і його підписка стирається.

Підписки — у state/web_push.json під печаткою: дописати туди чужу адресу означало б читати сповіщення замість власника,
тож файл без печатки чи з чужою не приймається (сторінка пристрою підпишеться знову сама). Ключ, яким ядро підписується
перед службами (VAPID), — у сховищі паролів. Звертатися ядро погоджується лише до відомих служб: адреса приходить від
пристрою, а запит іде з комп'ютера власника.
"""
from __future__ import annotations
import base64
import hashlib
import http.client
import json
import os
import pathlib
import queue
import re
import ssl
import threading
import time
from urllib.parse import urlsplit

from . import i18n, paths

FILE = paths.STATE / "web_push.json"
SEAL = "web_push"
SERVICE = "Mozok"
POLL_SEC = 2.0
WAIT_SEC = 8.0            # стільки нове має почекати, перш ніж іти на телефон
TTL = 6 * 3600            # скільки служба тримає сповіщення для вимкненого телефона, с
MAX_TITLE, MAX_TEXT = 80, 400
DONE_CAP = 20             # завершених ходів на пристрій за годину: розмова, що зациклилась, не має засипати телефон
TRIES = (0, 5, 30)        # паузи перед спробами, с
CONTACT = "https://github.com/V-Plum/mozok"      # RFC 8292 просить адресу того, хто надсилає: це сторінка програми, не людини
HOSTS = ("fcm.googleapis.com", "jmt17.google.com", "updates.push.services.mozilla.com", "web.push.apple.com")
SUFFIXES = (".push.apple.com", ".notify.windows.com", ".push.services.mozilla.com")
BAD_SUB = "Браузер дав підписку, якої Mozok не розуміє."
NO_STORE = "Сховище паролів Windows зараз не відповідає: сповіщення не ввімкнено. Спробуйте ще раз."


class PushError(Exception):
    pass


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(text) -> bytes:
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_\-]{1,200}={0,2}", text):
        raise ValueError("base64")
    text = text.rstrip("=")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _raw(pub) -> bytes:
    from cryptography.hazmat.primitives import serialization as s
    return pub.public_bytes(s.Encoding.X962, s.PublicFormat.UncompressedPoint)


def encrypt(text: bytes, p256dh: bytes, auth: bytes, salt: bytes | None = None, key=None) -> bytes:
    """RFC 8291 / 8188 (aes128gcm), один запис. salt і key задає лише тест."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    salt, key = salt or os.urandom(16), key or ec.generate_private_key(ec.SECP256R1())
    ours = _raw(key.public_key())
    shared = key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), p256dh))
    kdf = lambda size, salt_, info, of: HKDF(hashes.SHA256(), size, salt_, info).derive(of)   # noqa: E731
    ikm = kdf(32, auth, b"WebPush: info\0" + p256dh + ours, shared)
    cek, nonce = kdf(16, salt, b"Content-Encoding: aes128gcm\0", ikm), kdf(12, salt, b"Content-Encoding: nonce\0", ikm)
    return salt + (4096).to_bytes(4, "big") + bytes([len(ours)]) + ours + AESGCM(cek).encrypt(nonce, text + b"\x02", None)


def clean_sub(raw) -> dict:
    """Підписка браузера, перевірена до останнього поля: далі за нею ядро ходить в інтернет."""
    try:
        end, keys = raw["endpoint"], raw["keys"]
        if not isinstance(end, str) or len(end) > 1024 or not re.fullmatch(r"https://[!-~]+", end):
            raise ValueError("endpoint")
        u = urlsplit(end)
        host = u.hostname or ""
        if "@" in u.netloc or "\\" in end or u.port not in (None, 443) or not (host in HOSTS or host.endswith(SUFFIXES)):
            raise ValueError("host")
        pub, auth = unb64(keys["p256dh"]), unb64(keys["auth"])
        if len(auth) != 16:
            raise ValueError("auth")
        from cryptography.hazmat.primitives.asymmetric import ec
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pub)      # точка має лежати на кривій
        if len(pub) != 65:
            raise ValueError("p256dh")
    except (KeyError, TypeError, ValueError, AttributeError):
        raise PushError(BAD_SUB) from None
    return {"endpoint": end, "p256dh": b64(pub), "auth": b64(auth)}


def post(endpoint: str, body: bytes, headers: dict) -> int:
    """Один запит до служби сповіщень; переспрямувань не виконує. Повертає код відповіді."""
    u = urlsplit(endpoint)
    con = http.client.HTTPSConnection(u.hostname, 443, timeout=10, context=ssl.create_default_context())
    try:
        con.request("POST", (u.path or "/") + ("?" + u.query if u.query else ""), body, headers)
        return con.getresponse().status
    finally:
        con.close()


def _short(text, limit: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _tool(name) -> str:
    """mcp__сервер__інструмент → «сервер · інструмент», як на сторінці."""
    return re.sub(r"^mcp__([^_]+(?:_[^_]+)*?)__", r"\1 · ", str(name or ""))


def wording(item: dict, lang: str) -> tuple[str, str, str]:
    """(заголовок, текст, сторінка) для запиту чи завершеного ходу. Назви розмов і текст агента — чужі, їх не перекладаємо."""
    tr = lambda s: i18n.tr(s, lang)   # noqa: E731
    kind, name = item["kind"], str(item.get("title") or "")
    if kind == "approval":
        who = re.sub(r"^mcp:", "", str(item.get("actor") or ""))
        return f"{who} — {tr('просить дозволу')}", f"{tr(name)}: {tr(item.get('target') or '')}", "inbox"
    if kind == "ask":
        if item.get("question"):
            qs = (item.get("input") or {}).get("questions") if isinstance(item.get("input"), dict) else None
            first = qs[0].get("question") if isinstance(qs, list) and qs and isinstance(qs[0], dict) else ""
            return tr("Агент питає"), f"{name}: {first or ''}", "inbox"
        if item.get("plan"):
            return tr("Агент подав план"), f"{name}: {item.get('text') or ''}", "inbox"
        return tr("Агент просить дозволу"), f"{name}: {_tool(item.get('tool'))}", "inbox"
    head = tr("Хід агента завершився з помилкою") if kind == "failed" else tr("Агент закінчив")
    return head, name + (f": {item['text']}" if item.get("text") else ""), "inbox"


def alert_wording(text: str, lang: str) -> tuple[str, str]:
    """Сповіщення нотифікатора: знак на початку стає заголовком, рядки перекладаються кожен окремо."""
    head = "Mozok"
    for sign, title in (("✅ Відновлено: ", "Відновлено"), ("⚠️ ", "Проблема в домі")):
        if text.startswith(sign):
            head, text = i18n.tr(title, lang), text[len(sign):]
            break
    rows = [("• " + i18n.tr(r[2:], lang)) if r.startswith("• ") else i18n.tr(r, lang) for r in text.split("\n")]
    return head, "\n".join(rows)


class WebPush:
    def __init__(self, facade, log, seal=None, path: pathlib.Path | None = None, vault=None, send=post, now=time.time, home=None):
        self.facade, self.log, self._seal, self._path, self._send, self._now = facade, log, seal, path or FILE, send, now
        self._vault = vault or (seal.vault if seal is not None else None)
        self._user = "push:" + hashlib.sha256(str(home or paths.DATA).lower().encode("utf-8")).hexdigest()[:16]
        self._lock = threading.RLock()
        self._subs: dict[str, dict] = {}
        self._loaded = False                       # файл прочитано й звірено; доки сховище мовчить — ні
        self._key = None                           # приватний ключ VAPID
        self._tokens: dict[str, tuple[float, str]] = {}
        self._seen: set[str] | None = None         # що вже бачили; None — ще не дивились: те, що було до нас, не новина
        self._wait: dict[str, float] = {}          # нове → коли йому йти
        self._done: dict[str, list[float]] = {}
        self._tested: dict[str, float] = {}
        self._out: queue.Queue = queue.Queue(maxsize=200)
        self._stop = threading.Event()

    # ---- ключ і файл ----
    def _load(self) -> None:
        """Прочитати ключ і підписки один раз, коли сховище відповість. Кидає PushError, доки мовчить."""
        with self._lock:
            if self._loaded:
                return
            from cryptography.hazmat.primitives.asymmetric import ec
            try:
                if self._vault is None or self._seal is None:
                    raise RuntimeError("no store")
                kr = self._vault()
                text = kr.get_password(SERVICE, self._user)
                key = None
                if text:
                    try:
                        key = ec.derive_private_key(int.from_bytes(unb64(text), "big"), ec.SECP256R1())
                    except ValueError:
                        key = None
                fresh = key is None
                if fresh:
                    key = ec.generate_private_key(ec.SECP256R1())
                    text = b64(key.private_numbers().private_value.to_bytes(32, "big"))
                    kr.set_password(SERVICE, self._user, text)
                    if kr.get_password(SERVICE, self._user) != text:
                        raise RuntimeError("not kept")
                subs = {}
                if self._path.is_file():
                    raw = self._path.read_bytes()
                    st = self._seal.check(SEAL, raw)
                    if st == "off":
                        raise RuntimeError("store is off")
                    if st == "ok" and not fresh:      # новий ключ = старі підписки мертві: служби приймають лише той, на який підписано
                        subs = {k: v for k, v in json.loads(raw).items() if isinstance(v, dict) and self._valid(v)}
                    elif st != "ok":
                        self.log.warning("сповіщення на пристрої: файл підписок змінено не через Mozok — підписки почато заново")
            except Exception as e:               # noqa: BLE001 — сховище чи диск: без ключа сповіщень немає
                raise PushError(NO_STORE) from e
            self._key, self._subs, self._loaded = key, subs, True

    @staticmethod
    def _valid(v: dict) -> bool:
        try:
            clean_sub({"endpoint": v.get("endpoint"), "keys": {"p256dh": v.get("p256dh"), "auth": v.get("auth")}})
        except PushError:
            return False
        return v.get("what") in ("all", "asks") and isinstance(v.get("alerts"), bool) and v.get("lang") in ("uk", "en")

    def _write(self, subs: dict) -> None:
        raw = json.dumps(subs, sort_keys=True).encode("utf-8")
        try:
            if self._seal.stamp(SEAL, raw) is None:
                raise OSError("no store")
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_name(self._path.name + ".tmp")
            tmp.write_bytes(raw)
            tmp.replace(self._path)
        except OSError as e:
            raise PushError("Не вдалося записати налаштування сповіщень. Спробуйте ще раз.") from e
        self._subs = subs

    # ---- пристрій ----
    def view(self, sid: str) -> dict:
        self._load()
        with self._lock:
            s = self._subs.get(sid)
            return {"key": b64(_raw(self._key.public_key())), "on": s is not None, "what": s["what"] if s else "all", "alerts": s["alerts"] if s else True}

    def set(self, sid: str, sub, what="all", alerts=True, lang="uk") -> bool:
        """Увімкнути чи змінити. True — щойно ввімкнено (для журналу)."""
        self._load()
        rec = {**clean_sub(sub), "what": what if what in ("all", "asks") else "all", "alerts": alerts is not False, "lang": lang if lang in ("uk", "en") else "uk"}
        with self._lock:
            old = self._subs.get(sid)
            if old != rec:      # одна адреса — один пристрій: під'єднаний заново телефон не отримує все двічі
                self._write({**{k: v for k, v in self._subs.items() if v["endpoint"] != rec["endpoint"]}, sid: rec})
            return old is None

    def drop(self, sid: str, endpoint: str | None = None) -> bool:
        self._load()
        with self._lock:
            s = self._subs.get(sid)
            if s is None or (endpoint is not None and s["endpoint"] != endpoint):      # пристрій уже підписався наново
                return False
            self._write({k: v for k, v in self._subs.items() if k != sid})
            return True

    def test(self, sid: str) -> None:
        with self._lock:
            s = self._subs.get(sid)
            if s is None:
                raise PushError("Сповіщення на цьому пристрої вимкнено.")
            if self._now() - self._tested.get(sid, 0) < 5:
                return
            self._tested[sid] = self._now()
        self._queue(sid, "Mozok", i18n.tr("Сповіщення працюють.", s["lang"]), "inbox", "test")

    def on_ids(self) -> set[str]:
        with self._lock:
            return set(self._subs)

    def _ready(self) -> bool:
        """Чи є кому надсилати: доки ніхто не вмикав, ні ключа, ні файла не створюємо."""
        if not self._loaded:
            if not self._path.is_file():
                return False
            try:
                self._load()
            except PushError:
                return False
        return bool(self._subs)

    # ---- що надсилати ----
    def _targets(self) -> list[tuple[str, dict, str]]:
        """Підписані пристрої, які зараз мають доступ: (сеанс, підписка, рівень). Решту прибирає."""
        with self._lock:
            subs = dict(self._subs)
        out, gone = [], []
        for sid, s in subs.items():
            lv = self.facade.web.level(sid)
            if lv:
                out.append((sid, s, lv))
            elif lv is None:
                gone.append(sid)
        for sid in gone:
            try:
                self.drop(sid)
            except PushError as e:
                self.log.warning("сповіщення на пристрої: підписку відкликаного пристрою ще не стерто (%s)", e)
        return out

    def alert(self, text: str, critical: bool = False) -> None:
        """Сповіщення про дім — від нотифікатора: Mute й групування вже враховано."""
        for sid, s, _lv in self._targets() if self._ready() else ():
            if s["alerts"]:
                head, body = alert_wording(text, s["lang"])
                self._queue(sid, head, body, "overview", "alert:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], critical)

    def _waiting(self) -> list[dict]:
        """Те, що чекає на людину, крім проблем дому (їх несе alert)."""
        gw, chats = getattr(self.facade, "gateway", None), getattr(self.facade, "chats", None)
        out = [dict(a, id="approval:" + a["id"], kind="approval") for a in (gw.approvals.pending() if gw else [])]
        return out + (chats.inbox() if chats is not None else [])

    def tick(self) -> None:
        targets = self._targets() if self._ready() else []
        if not targets:
            self._seen, self._wait = None, {}
            return
        items, now = {i["id"]: i for i in self._waiting()}, self._now()
        if self._seen is None:
            self._seen = set(items)
            return
        for iid in items:
            if iid not in self._seen:
                self._wait[iid] = now + WAIT_SEC
        self._seen = set(items)
        for iid, due in list(self._wait.items()):
            if iid not in items:                       # уже відповіли або прочитали
                del self._wait[iid]
            elif now >= due:
                del self._wait[iid]
                if self.facade.mute_until() is None:
                    self._item(items[iid], targets)

    def _item(self, item: dict, targets) -> None:
        kind = item["kind"]
        for sid, s, lv in targets:
            if lv == "view" or (kind != "approval" and lv != "full"):
                continue
            if kind not in ("approval", "ask"):
                if s["what"] != "all":
                    continue
                recent = [t for t in self._done.get(sid, []) if self._now() - t < 3600]
                self._done[sid] = recent
                if len(recent) >= DONE_CAP:
                    continue
                recent.append(self._now())
            self._queue(sid, *wording(item, s["lang"]), item["id"], kind in ("approval", "ask"))

    # ---- надсилання ----
    def _queue(self, sid: str, title: str, body: str, page: str, tag: str, urgent: bool = False) -> None:
        msg = json.dumps({"title": _short(title, MAX_TITLE), "body": _short(body, MAX_TEXT), "page": page, "tag": tag}, ensure_ascii=False).encode("utf-8")
        try:
            self._out.put_nowait((sid, msg, urgent))
        except queue.Full:
            self.log.warning("сповіщення на пристрої: черга повна, одне пропущено")

    def _auth(self, endpoint: str) -> str:
        """Підпис ядра для служби (RFC 8292), годину той самий."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
        u, now = urlsplit(endpoint), self._now()
        aud = f"https://{u.hostname}"
        at, tok = self._tokens.get(aud, (0.0, ""))
        if not 0 <= now - at < 3600:
            part = lambda d: b64(json.dumps(d, separators=(",", ":")).encode())   # noqa: E731
            head = part({"typ": "JWT", "alg": "ES256"}) + "." + part({"aud": aud, "exp": int(now) + 12 * 3600, "sub": CONTACT})
            r, s = decode_dss_signature(self._key.sign(head.encode(), ec.ECDSA(hashes.SHA256())))
            tok = head + "." + b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
            self._tokens[aud] = (now, tok)
        return f"vapid t={tok}, k={b64(_raw(self._key.public_key()))}"

    def deliver(self, sid: str, msg: bytes, urgent: bool = False) -> bool:
        """Надіслати одному пристроєві. Адреси служби в журнал не пишемо: вона — ключ до сповіщень пристрою."""
        for pause in TRIES:
            if pause and self._stop.wait(pause):
                return False
            with self._lock:
                s = self._subs.get(sid)
            if s is None or not self.facade.web.level(sid):      # відкликали, доки чекало
                return False
            try:
                code = self._send(s["endpoint"], encrypt(msg, unb64(s["p256dh"]), unb64(s["auth"])),
                                  {"Authorization": self._auth(s["endpoint"]), "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                                   "TTL": str(TTL), "Urgency": "high" if urgent else "normal"})
            except (OSError, http.client.HTTPException) as e:
                self.log.info("сповіщення на пристрої: служба не відповіла (%s)", type(e).__name__)
                continue
            if 200 <= code < 300:
                return True
            if code in (404, 410):      # підписки більше немає: застосунок стерли чи дозвіл забрали
                self.log.info("сповіщення на пристрої: браузер скасував підписку")
                try:
                    self.drop(sid, s["endpoint"])
                except PushError as e:
                    self.log.warning("сповіщення на пристрої: мертву підписку ще не стерто (%s)", e)
                return False
            self.log.warning("сповіщення на пристрої: служба %s відповіла %s", urlsplit(s["endpoint"]).hostname, code)
            if code != 429 and code < 500:
                return False
        return False

    # ---- робота ----
    def start(self) -> None:
        for fn, name in ((self._poll, "web-push"), (self._sender, "web-push-send"), (self._sender, "web-push-send2")):
            threading.Thread(target=fn, name=name, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _poll(self) -> None:
        said = False
        while not self._stop.wait(POLL_SEC):
            try:
                self.tick()
                said = False
            except Exception as e:               # noqa: BLE001 — один збій не має вимкнути сповіщення до перезапуску
                if not said:
                    self.log.warning("сповіщення на пристрої: %r", e)
                said = True

    def _sender(self) -> None:
        while not self._stop.is_set():
            try:
                job = self._out.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                self.deliver(*job)
            except Exception as e:               # noqa: BLE001
                self.log.warning("сповіщення на пристрої: не надіслано (%s)", type(e).__name__)


def routes(facade, session_of, lang_of) -> list:
    """Шляхи мережевого порту: кожен пристрій керує лише своїми сповіщеннями."""
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    async def handler(r):
        push, sess = getattr(facade, "push", None), session_of(r)
        if sess is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        lang = lang_of(r)
        if push is None:
            return JSONResponse({"error": "no push"}, status_code=404)
        try:
            if r.method == "POST":
                raw = bytearray()
                async for part in r.stream():
                    raw += part
                    if len(raw) > 8192:
                        return JSONResponse({"error": "too large"}, status_code=413)
                try:
                    body = json.loads(bytes(raw))
                except ValueError:
                    body = None
                if not isinstance(body, dict):
                    return JSONResponse({"error": "json"}, status_code=400)
                who = "web:" + sess["name"]
                if body.get("off") is True:
                    if await run_in_threadpool(push.drop, sess["id"]):
                        facade.journal.add(who, "web.push", True, "Сповіщення на пристрій вимкнено")
                elif body.get("test") is True:
                    await run_in_threadpool(push.test, sess["id"])
                elif await run_in_threadpool(push.set, sess["id"], body.get("sub"), body.get("what"), body.get("alerts"), lang):
                    facade.journal.add(who, "web.push", True, "Сповіщення на пристрій увімкнено")
            return JSONResponse(await run_in_threadpool(push.view, sess["id"]), headers={"Cache-Control": "no-store"})
        except PushError as e:
            return JSONResponse({"error": i18n.tr(str(e), lang)}, status_code=400)
    return [Route("/api/v1/web/push", handler, methods=["GET", "POST"])]

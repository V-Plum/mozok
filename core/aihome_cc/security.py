"""Вартовий безпеки дому (AH-204): нові пристрої в мережі, вхід у Home Assistant, довгі токени, сертифікати,
відкритість Mozok назовні.

Лише читає й показує. Нічого не блокує, не видаляє й не міняє ні в роутері, ні в Home Assistant: що робити зі
знахідкою, вирішує людина. Чого перевірити не вдалося (роутер не показує переадресацію портів, токенові бракує
прав), про те сказано прямо — тиша не видається за «усе гаразд».
"""
from __future__ import annotations
import ipaddress
import json
import pathlib
import socket
import ssl
import threading
import time
import urllib.parse

from . import paths
from .engines.base import Engine

GROUP = "network"
TICK = 300
SLOW_EVERY = 3600                 # Home Assistant і сертифікати міняються рідко
SETTLE_DAYS = 14                  # нового пристрою ніхто не позначив — далі він просто знайомий (із записом у журналі)
TOKEN_IDLE_DAYS = 90
CERT_WARN_DAYS, CERT_NOTE_DAYS = 14, 30
MOZOK_PORTS = (8787, 8788, 8791)
MAX_NEW = 200
MANY_NEW = 3                      # більше нових одразу — одне сповіщення, а не по одному на пристрій
RETRY_SEC = 300                   # Home Assistant не відповів — питаємо знову невдовзі, а не за годину
STATE_VERSION = 2
GONE_SEC = 6 * 3600               # роутера немає в налаштуваннях стільки — лише тоді його знахідки й відлік прибираються
_STATE = paths.STATE / "security.json"


def random_mac(m: str) -> bool:
    return len(m) > 1 and m[1] in "26ae"


def cert_days(host: str, port: int, timeout: float = 8, now=time.time) -> tuple[float | None, str]:
    """Скільки днів лишилось сертифікатові, якому система довіряє. (None, причина) — дізнатись не вдалось;
    (-1, "") — він уже не діє. Власні сертифікати (роутер, запам'ятаний за відбитком) сюди не належать."""
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw, ctx.wrap_socket(raw, server_hostname=host) as s:
            cert = s.getpeercert() or {}
        return (ssl.cert_time_to_seconds(cert["notAfter"]) - now()) / 86400, ""
    except ssl.SSLCertVerificationError as e:
        if getattr(e, "verify_code", None) == 10:           # X509_V_ERR_CERT_HAS_EXPIRED
            return -1, ""
        return None, "не визнано"
    except (OSError, ValueError, KeyError, ssl.SSLError):
        return None, "немає відповіді"


def own_addresses() -> list[str]:
    """Усі IPv4-адреси цього комп'ютера (і приватні, і ні)."""
    out: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.168.255.255", 9))                # пакет не надсилається, лише вибір маршруту
            out.append(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        out += [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return list(dict.fromkeys(a for a in out if not a.startswith("127.")))


def _public(addr: str) -> bool:
    try:
        return ipaddress.ip_address(addr).is_global
    except ValueError:
        return False


def _resolve(host: str) -> list[str]:
    try:
        return list({i[4][0] for i in socket.getaddrinfo(host, None, socket.AF_INET)})
    except OSError:
        return []


def _days(sec: float) -> int:
    return int(sec // 86400)


def _stamp(v) -> float | None:
    """Час із відповіді Home Assistant (ISO 8601) → секунди."""
    if not isinstance(v, str) or not v:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _clip(v, limit: int = 40) -> str:
    """Назва з роутера чи Home Assistant — чужий текст: один рядок, без керівних символів і лапок-ялинок (у текстах
    Mozok вона стоїть у «…» — закрити їх зсередини не можна), обмеженої довжини."""
    s = "".join(c for c in str(v or "") if c.isprintable() and c not in "«»").strip()
    return s[:limit] + ("…" if len(s) > limit else "")


class SecurityError(Exception):
    """Текст для людини."""


class Security(Engine):
    name = "security"

    def __init__(self, facade, log, state: pathlib.Path = _STATE, now=time.time, addresses=own_addresses, cert=cert_days, resolve=_resolve):
        super().__init__(facade, log, TICK)
        self._file, self._now, self._addresses, self._cert, self._resolve = state, now, addresses, cert, resolve
        self._lock = threading.RLock()
        self._ticking = threading.Lock()          # один прохід за раз: рушій і кнопка «Знаю» не публікують навперейми
        self.confirmed: dict[str, str] = {}
        self.findings: list[dict] = []
        self.gaps: list[str] = []
        self._slow: tuple | None = None           # (коли, знахідки, прогалини, чи вдалось, межі)
        self._at: float | None = None
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("v") != STATE_VERSION:
                raise ValueError
        except (OSError, ValueError):
            raw = {}
        self._known: dict[str, float] = {str(k): float(v) for k, v in (raw.get("known") or {}).items() if isinstance(v, (int, float))}
        self._new: dict[str, dict] = {str(k): v for k, v in (raw.get("new") or {}).items()
                                      if isinstance(v, dict) and isinstance(v.get("at"), (int, float))}
        self._over = False                        # нових більше, ніж уміщається
        self._absent: dict[str, float] = {}       # роутер зник із налаштувань: відколи (разовий збій читання — не привід стирати)
        self.limits: list[str] = []               # чого Mozok не бачить за самою будовою дому — не «перевірку пропущено»
        self._base: dict[str, float] = {str(k): float(v) for k, v in (raw.get("base") or {}).items() if isinstance(v, (int, float))}

    def _save(self) -> None:
        tmp = self._file.with_name(self._file.name + ".tmp")
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"v": STATE_VERSION, "known": self._known, "new": self._new, "base": self._base}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._file)
        except OSError as e:
            self.log.warning("безпека: стан не записався: %r", e)

    # ---- мережа: нові пристрої й переадресація портів ----
    def _routers(self, gaps: list[str], limits: list[str]) -> tuple[list[tuple[dict, dict, bool | str]], set[str] | None]:
        """[(запис роутера, дані знімка, чи свіжі: True, False або "part" — свіжі, але без клієнтів частини точок)] і id усіх під'єднаних роутерів (None — мережі немає).
        Лише з пам'яті мережевого рушія: сам роутера не питає. Роутер без даних чи з давніми — прогалина вголос."""
        net = getattr(self.facade, "network", None)
        try:
            pairs = net.cached() if net is not None and net.configured() else []
        except Exception as e:           # noqa: BLE001 — не знаємо, що з роутерами: нічого не стираємо
            self.log.info("безпека: мережу не прочитано: %r", e)
            gaps.append("Стан мережі прочитати не вдалося: нові пристрої й відкриті порти не перевірено.")
            return [], None
        if not pairs:
            limits.append("Роутер не під'єднано: нові пристрої в мережі й відкриті порти Mozok не бачить.")
            return [], set()
        out = []
        for rec, s in pairs:
            name = _clip(rec.get("name") or rec.get("id"))
            data = (s or {}).get("data")
            if not isinstance(data, dict):
                gaps.append(f"Роутер «{name}» ще не відповів: нові пристрої й відкриті порти на ньому не перевірено.")
                continue
            error = (s or {}).get("error")
            fresh = "part" if error == "partial" else not error
            if fresh == "part":
                gaps.append(f"Роутер «{name}» зараз показує не всі пристрої: частина його точок не відповідає.")
            elif not fresh:
                gaps.append(f"Роутер «{name}» зараз не відповідає: дані про мережу можуть бути застарілими.")
            out.append((rec, data, fresh))
        return out, {str(rec.get("id")) for rec, _ in pairs}

    def _devices(self, rows: list[tuple[dict, dict, bool]], live: set[str] | None, now: float) -> bool:
        """Звіряє клієнтів роутерів зі знайомими. Перший повний знімок роутера — відлік: усе, що в ньому є, знайоме.
        Порожній, давній чи неповний знімок відліком не стає: інакше наступного разу новим виявився б увесь дім. А коли
        відлік уже є, з неповного звіряємо тих, кого видно; кого не видно — ті лишаються знайомими."""
        changed = False
        self._over = False
        for rec, data, fresh in rows:
            rid = str(rec.get("id"))
            seen = [c for c in data.get("clients") or [] if isinstance(c, dict) and c.get("id")]
            if not fresh:
                continue
            if rid not in self._base:
                if not seen or fresh == "part":
                    continue
                for c in seen + [k for k in data.get("known") or [] if isinstance(k, dict) and k.get("id")]:
                    m = str(c["id"])
                    if m not in self._new:                    # уже помічений новим лишається знахідкою: відлік її не знімає
                        self._known.setdefault(m, now)
                self._base[rid] = now
                changed = True
                continue
            for c in seen:
                m = str(c["id"])
                if m in self._known:
                    continue
                row = self._new.get(m)
                info = {"name": _clip(c.get("name") or m), "ip": _clip(c.get("ip") or "", 40), "vendor": _clip(c.get("vendor") or "", 40),
                        "wired": bool(c.get("wired")), "network": _clip(c.get("network") or c.get("ssid") or "", 40), "router": rid}
                if row is None:
                    if len(self._new) >= MAX_NEW:             # повінь адрес (гостьова мережа, атака) не роздуває файл —
                        self._over = True                     # але про це сказано: за повінню може ховатись справжній пристрій
                        continue
                    self._new[m] = {**info, "at": now, "last": now}
                    changed = True
                    self.facade.journal.add("ядро", "security.new_device", True, f"Безпека: у мережі новий пристрій «{info['name']}»")
                elif now - row.get("last", 0) >= TICK:
                    row.update(info, last=now)
                    changed = True
        arrived = [m for m, row in self._new.items() if row["at"] == now]
        if len(arrived) > MANY_NEW:      # група лишається групою й після перезапуску: позначка — одразу, разом із записом
            for m in arrived:
                self._new[m]["many"] = True
        for m, row in list(self._new.items()):
            if now - row["at"] >= SETTLE_DAYS * 86400:
                self._known[m] = row["at"]
                del self._new[m]
                changed = True
                self.facade.journal.add("ядро", "security.settled", True,
                                        f"Безпека: пристрій «{row.get('name') or m}» у мережі вже {SETTLE_DAYS} днів, його ніхто не позначив — далі він вважається знайомим")
        if live is not None:             # роутер прибрали з налаштувань надовго — його знахідки й відлік не висять далі
            mine = set(self._base) | {str(r.get("router")) for r in self._new.values()}
            for rid in list(self._absent):
                if rid in live or rid not in mine:
                    del self._absent[rid]
            for rid in mine - live:
                if now - self._absent.setdefault(rid, now) >= GONE_SEC:
                    dropped = [m for m, r in self._new.items() if str(r.get("router")) == rid]
                    for m in dropped:
                        del self._new[m]
                    self._base.pop(rid, None)
                    del self._absent[rid]
                    changed = True
                    self.facade.journal.add("ядро", "security.router_gone", True,
                                            f"Безпека: роутер від'єднано понад {GONE_SEC // 3600} год тому — його знахідок прибрано: {len(dropped)}; під'єднаний знову почне з нового відліку")
        return changed

    def _exposure(self, rows: list[tuple[dict, dict, bool]], add, gaps: list[str], limits: list[str]) -> None:
        mine = self._addresses()
        web = getattr(self.facade, "web", None)
        try:
            lan_open = bool(web and web.enabled())
        except Exception:                # noqa: BLE001
            lan_open = False
        outside = [a for a in mine if _public(a)]
        if outside and lan_open:
            add("sec:public", "warn", "Цей комп'ютер має адресу, видиму з інтернету, а доступ до Mozok із мережі ввімкнено",
                f"адреса {outside[0]}: вікно Mozok може бути досяжним ззовні. Mozok розрахований лише на домашню мережу")
        if rows and not mine:
            gaps.append("Адресу цього комп'ютера в мережі визначити не вдалося: чи веде якась переадресація саме на Mozok, не перевірено.")
        home = getattr(self.facade, "home", None)
        ha_ips, ha_port = [], None
        try:
            u = urllib.parse.urlsplit(home.url()) if home is not None and home.url() else None
            if u and u.hostname:
                ha_ips, ha_port = self._resolve(u.hostname), u.port or (443 if u.scheme == "https" else 80)
        except Exception:                # noqa: BLE001 — дивна адреса: переадресацію на HA просто не шукаємо
            ha_ips, ha_port = [], None
        for rec, data, _fresh in rows:
            rid, name = str(rec.get("id")), _clip(rec.get("name") or rec.get("id"))
            fw = data.get("forwards")
            if "forwards" in data and not isinstance(fw, list):      # роутер уміє, але зараз не віддав — це невдала перевірка
                gaps.append(f"Переадресацію портів на роутері «{name}» прочитати не вдалося: чи відкрито щось в інтернет, не перевірено.")
                continue
            if not isinstance(fw, list):
                limits.append(f"Роутер «{name}» не показує переадресацію портів: чи відкрито щось в інтернет, Mozok не знає.")
                continue
            live = [f for f in fw if isinstance(f, dict) and f.get("enabled", True)]
            for f in live:
                to_ip, to_port, port = _clip(f.get("to_ip"), 45), _clip(f.get("to_port"), 30), _clip(f.get("port"), 30)
                label, proto = _clip(f.get("name") or "?"), _clip(f.get("proto"), 12).lower()
                key = f"sec:forward:{rid}:{proto}:{port}:{to_ip}:{to_port}"
                if to_ip in mine and proto != "udp" and _covers(to_port, MOZOK_PORTS):       # Mozok слухає лише TCP
                    add(key, "warn", f"Порт Mozok відкрито в інтернет: переадресація «{label}» на роутері «{name}»",
                        f"зовнішній порт {port} веде на цей комп'ютер, порт {to_port}. Mozok розрахований лише на домашню мережу — приберіть переадресацію")
                elif to_ip in ha_ips and proto != "udp" and _covers(to_port, (ha_port,)):
                    add(key, "note", f"Home Assistant відкрито в інтернет: переадресація «{label}» на роутері «{name}»",
                        "якщо це навмисно — переконайтесь, що в кожного користувача ввімкнено двофакторний вхід")
            add(f"sec:forwards:{rid}", "ok", f"Переадресація портів на роутері «{name}»: {len(live)}" if live else f"На роутері «{name}» жоден порт не відкрито в інтернет",
                " · ".join(f"{_clip(f.get('name') or '?', 30)} → {_clip(f.get('to_ip'), 45)}:{_clip(f.get('to_port'), 30)}" for f in live[:4])
                + (f" · +{len(live) - 4}" if len(live) > 4 else ""))

    # ---- Home Assistant: вхід, токени, сертифікат ----
    def _home(self, now: float) -> tuple[list[dict], list[str], list[str], bool]:
        """(знахідки, прогалини, межі, чи все вдалося спитати)."""
        out: list[dict] = []
        gaps: list[str] = []
        limits: list[str] = []

        def add(id, state, title, detail=""):
            out.append({"id": id, "state": state, "title": title, "detail": detail})
        home = getattr(self.facade, "home", None)
        if home is None or not home.configured():
            limits.append("Home Assistant не під'єднано: вхід, токени й сертифікат не перевірено.")
            return out, gaps, limits, False          # під'єднають — побачимо за кілька хвилин, а не за годину
        try:
            url = urllib.parse.urlsplit(home.url())
            host, port = url.hostname, url.port or 443
        except ValueError:
            url, host, port = None, None, 443
        if url is not None and url.scheme == "https" and host:
            days, why = self._cert(host, port)
            if days is None:
                if why == "не визнано":
                    limits.append("Сертифікат Home Assistant цей комп'ютер не визнає (власний або виданий на іншу адресу): термін його дії не перевірено.")
                else:
                    gaps.append("Сертифікат Home Assistant перевірити не вдалося: немає відповіді.")
            elif days < 0:
                add("sec:cert:ha", "warn", "Сертифікат Home Assistant більше не діє", "з'єднання з ним браузери й застосунки вважатимуть небезпечним")
            elif days < CERT_WARN_DAYS:
                add("sec:cert:ha", "warn", f"Сертифікат Home Assistant спливає за {int(days)} дн.", "якщо він не поновлюється сам, поновіть його")
            elif days < CERT_NOTE_DAYS:
                add("sec:cert:ha", "note", f"Сертифікат Home Assistant спливає за {int(days)} дн.", "зазвичай він поновлюється сам")
            else:
                add("sec:cert:ha", "ok", "Сертифікат Home Assistant чинний", f"ще {int(days)} дн.")
        try:                             # одне з'єднання на всі три запитання; відмова на окреме — None на його місці
            me, users, tokens = home.ws({"type": "auth/current_user"}, {"type": "config/auth/list"}, {"type": "auth/refresh_tokens"})
        except Exception as e:           # noqa: BLE001
            self.log.info("безпека: Home Assistant не відповів: %r", e)
            gaps.append("Home Assistant не відповів: вхід і токени не перевірено.")
            return out, gaps, limits, False
        if not isinstance(me, dict) or not me:
            gaps.append("Home Assistant не відповів: вхід і токени не перевірено.")
            return out, gaps, limits, False
        who = _clip(me.get("name") or "?")
        if not any(isinstance(m, dict) and m.get("enabled") for m in me.get("mfa_modules") or []):
            add("sec:mfa:self", "note", f"Користувач Home Assistant «{who}», під яким працює Mozok, без двофакторного входу",
                "для окремого службового користувача з входом лише з домашньої мережі це прийнятно")
        if not isinstance(users, list) and me.get("is_admin"):
            gaps.append("Перелік користувачів Home Assistant отримати не вдалося: користувачів не перевірено.")
        elif not isinstance(users, list):
            limits.append("Перелік користувачів Home Assistant недоступний: токен Mozok не має прав адміністратора.")
        else:
            people = [u for u in users if isinstance(u, dict) and u.get("is_active") and not u.get("system_generated")]
            far = [_clip(u.get("name") or u.get("username") or "?", 30) for u in people
                   if not u.get("local_only") and u.get("credentials", True)                  # без способу входу увійти не можна
                   and (u.get("is_owner") or "system-admin" in (u.get("group_ids") or []))]
            if far:
                add("sec:admins", "note", "Адміністратори Home Assistant із входом з інтернету: " + ", ".join(f"«{n}»" for n in far[:6]) + (f" (+{len(far) - 6})" if len(far) > 6 else ""),
                    "перевірте, що в кожного ввімкнено двофакторний вхід: Home Assistant показує це лише самому користувачеві, тож Mozok цього не бачить")
            add("sec:users", "ok", f"Користувачі Home Assistant: {len(people)}", f"адміністраторів із входом з інтернету: {len(far)}")
        if not isinstance(tokens, list):
            gaps.append("Перелік довгих токенів Home Assistant отримати не вдалося: токени не перевірено.")
        else:
            long = [t for t in tokens if isinstance(t, dict) and t.get("type") == "long_lived_access_token"]
            idle = []
            for t in long:
                if t.get("is_current"):
                    continue
                used, made = _stamp(t.get("last_used_at")), _stamp(t.get("created_at"))
                since = used if used is not None else made
                if since is not None and now - since >= TOKEN_IDLE_DAYS * 86400:
                    idle.append((_clip(t.get("client_name") or "?", 40), _days(now - since)))
            if idle:
                add("sec:tokens", "note", f"Довгі токени Home Assistant, якими не користувались понад {TOKEN_IDLE_DAYS} днів (у дужках — скільки): "
                    + ", ".join(f"«{n}» ({d})" for n, d in idle[:5]) + (f" (+{len(idle) - 5})" if len(idle) > 5 else ""),
                    f"користувач «{who}». Непотрібний токен краще видалити в профілі Home Assistant: він діє роками")
            else:
                add("sec:tokens", "ok", f"Довгі токени Home Assistant користувача «{who}»: {len(long)}", "усіма користувались останнім часом" if long else "")
        limits.append("Токени інших користувачів Home Assistant Mozok не бачить: кожен бачить лише свої, у своєму профілі.")
        return out, gaps, limits, True

    # ---- один прохід ----
    def tick(self) -> dict:
        with self._ticking:
            return self._tick()

    def _tick(self) -> dict:
        now = self._now()
        found: list[dict] = []
        gaps: list[str] = []
        limits: list[str] = []

        def add(id, state, title, detail=""):
            if not any(f["id"] == id for f in found):       # однакові правила на роутері — один рядок
                found.append({"id": id, "state": state, "title": title, "detail": detail})
        rows, live = self._routers(gaps, limits)
        with self._lock:
            if self._devices(rows, live, now):
                self._save()
            checked = any(str(rec.get("id")) in self._base for rec, _d, _f in rows)
            over = self._over
        try:
            self._exposure(rows, add, gaps, limits)
        except Exception as e:           # noqa: BLE001 — одна невдала перевірка не має зупинити решту
            self.log.warning("безпека: перевірка відкритих портів: %r", e)
            gaps.append("Відкриті порти не перевірено: збій перевірки.")
        if over:
            gaps.append(f"Нових пристроїв більше, ніж Mozok показує ({MAX_NEW}): решту видно в роутері.")
        for rec, _d, fresh in rows:
            if fresh is True and str(rec.get("id")) not in self._base:
                gaps.append(f"Роутер «{_clip(rec.get('name') or rec.get('id'))}» не показав жодного клієнта: відліку знайомих пристроїв іще немає.")
            elif fresh == "part" and str(rec.get("id")) not in self._base:
                gaps.append(f"Роутер «{_clip(rec.get('name') or rec.get('id'))}» ще жодного разу не показав усіх пристроїв: про нові Mozok не попередить, доки мовчазна точка не відповість або її не приберуть із роутера.")
        slow = self._slow
        if slow is None or now - slow[0] >= (SLOW_EVERY if slow[3] else RETRY_SEC):
            try:
                h, g, lim, good = self._home(now)
            except Exception as e:       # noqa: BLE001
                self.log.warning("безпека: перевірка Home Assistant: %r", e)
                h, g, lim, good = [], ["Home Assistant не перевірено: збій перевірки."], [], False
            self._slow = slow = (now, h, g, good, lim)
        for f in slow[1]:
            add(f["id"], f["state"], f["title"], f["detail"])
        gaps += slow[2]
        limits += slow[4]
        with self._lock:                 # нові пристрої — з пам'яті в мить публікації: щойно позначений «знаю» не повертається
            fresh_rows = self._new_rows()
            if checked and not fresh_rows:
                fresh_rows = [{"id": "sec:devices", "state": "ok", "title": "Нових пристроїв у мережі немає", "detail": f"знайомих: {len(self._known)}"}]
            found = fresh_rows + found
            problems = self._problems(found)
            changed = set(problems) != set(self.confirmed)
            self.confirmed, self.findings, self.gaps, self._at = problems, found, list(dict.fromkeys(gaps)), now
            self.limits = list(dict.fromkeys(limits))
        if changed:
            self.log.info("безпека: %s", "; ".join(problems.values()) or "зауважень немає")
            self.facade.run_engine_now("watchdog")
        return {"warn": len(problems), "notes": sum(1 for f in found if f["state"] == "note"), "gaps": len(gaps)}

    def _new_rows(self) -> list[dict]:
        out = []
        for m, row in sorted(self._new.items(), key=lambda kv: -kv[1]["at"]):
            where = " · ".join(x for x in (row.get("ip"), row.get("vendor"), "кабель" if row.get("wired") else row.get("network"),
                                           "приватна адреса" if random_mac(m) else "") if x)
            out.append({"id": "sec:new:" + m, "state": "warn", "title": f"Новий пристрій у мережі: «{row.get('name') or m}»", "detail": where})
        return out

    def _problems(self, found: list[dict]) -> dict[str, str]:
        """Що йде вартовому. Пристрої, що з'явились одним проходом, якщо їх багато, — одне сповіщення на всю групу;
        ключ пристрою чи групи потім не міняється, тож кожен, хто прийшов пізніше, — нове сповіщення."""
        out = {f["id"]: f["title"] for f in found if f["state"] == "warn" and not f["id"].startswith("sec:new:")}
        groups: dict[float, list[str]] = {}
        for m, row in self._new.items():
            groups.setdefault(row["at"], []).append(m)
        for at, macs in groups.items():
            if row_many := (len(macs) > MANY_NEW or self._new[macs[0]].get("many")):
                for m in macs:
                    self._new[m]["many"] = True               # група лишається групою, навіть коли частину вже позначено
            if row_many:
                out[f"sec:new:batch:{int(at)}"] = f"Нових пристроїв у мережі: {len(macs)}"
            else:
                out.update({"sec:new:" + m: f"Новий пристрій у мережі: «{self._new[m].get('name') or m}»" for m in macs})
        return out

    # ---- для інтерфейсу, огляду й агента ----
    def describe(self) -> dict:
        with self._lock:
            order = {"warn": 0, "note": 1, "ok": 2}
            rows = sorted(self.findings, key=lambda f: order.get(f["state"], 3))
            return {"findings": [{**f, **({"device": f["id"][8:]} if f["id"].startswith("sec:new:") else {})} for f in rows],
                    "gaps": [{"title": g} for g in self.gaps + self.limits], "at": self._at, "new": len(self._new), "settle_days": SETTLE_DAYS}

    def rows(self) -> list[dict]:
        """Рядки огляду: проблеми, примітки одним рядком і чесне «не перевірено» — замість зеленого «зауважень немає»."""
        with self._lock:
            if self._at is None:
                return [{"id": "sec:state", "state": "unknown", "title": "Безпека дому: ще не перевірено", "detail": ""}]
            out = [{"id": k, "state": "warn", "title": v, "detail": "Безпека дому"} for k, v in self.confirmed.items()]
            notes = sum(1 for f in self.findings if f["state"] == "note")
            if self.gaps:                # лише перевірки, що не вдались; чого Mozok не бачить за будовою дому — у картці
                out.append({"id": "sec:gaps", "state": "unknown", "title": f"Безпека дому: перевірено не все ({len(self.gaps)})", "detail": self.gaps[0]})
            if not out and not self.findings:         # ні роутера, ні Home Assistant: зелений рядок тут був би неправдою
                out.append({"id": "sec:state", "state": "unknown", "title": "Безпека дому: перевіряти нічого",
                            "detail": "під'єднайте роутер або Home Assistant"})
            if not out:
                out.append({"id": "sec:state", "state": "ok", "title": "Зауважень щодо безпеки немає",
                            "detail": " · ".join(x for x in (f"приміток: {notes}" if notes else "", f"поза полем зору: {len(self.limits)}" if self.limits else "") if x)})
            return out

    def know(self, device: str, actor: str) -> dict:
        """«Знаю цей пристрій» (або всі — device = "all"): знахідка зникає, пристрій стає знайомим."""
        with self._lock:
            which = list(self._new) if device == "all" else [device] if device in self._new else []
            if not which:
                raise SecurityError("Такого нового пристрою немає.")
            now, names = self._now(), []
            for m in which:
                names.append(self._new[m].get("name") or m)
                self._known[m] = now
                del self._new[m]
            self._save()
            # одразу з пам'яті, без запитів до роутера й Home Assistant: відповідь не чекає на мережу
            rest = [f for f in self.findings if not f["id"].startswith("sec:new:") and f["id"] != "sec:devices"]
            self.findings = (self._new_rows() or ([{"id": "sec:devices", "state": "ok", "title": "Нових пристроїв у мережі немає",
                                                    "detail": f"знайомих: {len(self._known)}"}] if self._base else [])) + rest
            problems = self._problems(self.findings)
            changed, self.confirmed = set(problems) != set(self.confirmed), problems
        self.facade.journal.add(actor, "security.known", True, "Безпека: пристрої позначено знайомими — " + ", ".join(f"«{n}»" for n in names[:8])
                                + (f" (+{len(names) - 8})" if len(names) > 8 else ""))
        if changed:
            self.facade.run_engine_now("watchdog")
        self.request_run()
        return self.describe()


def _covers(port, wanted) -> bool:
    """Чи зачіпає порт переадресації («8788», «8000-9000», «80,443») один із потрібних."""
    for part in str(port or "").replace(" ", "").split(","):
        lo, _, hi = part.partition("-")
        try:
            a, b = int(lo), int(hi or lo)
        except ValueError:
            continue
        if any(w is not None and a <= int(w) <= b for w in wanted):
            return True
    return False


def register(reg, sec: Security) -> None:
    from .checks import Check

    def run(_wd, _mem, _auth):
        if sec._at is None:              # до першого проходу — «не знаю»: виняток лишає вартовому попередні проблеми,
            raise RuntimeError("безпеку дому ще не перевірено")     # а порожній перелік він прийняв би за «все минуло»
        return list(sec.confirmed.items())
    reg.register(Check("security", "Безпека дому", GROUP, ("sec:",), "Зауважень щодо безпеки немає", run,
                       "Нові пристрої в мережі, порти, відкриті в інтернет, сертифікат і вхід у Home Assistant, довгі токени. "
                       "Лише показує: нічого не блокує й не змінює.", rows=sec.rows))

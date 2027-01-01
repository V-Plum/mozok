"""Канал команди `mozok owner` (AH-317): сокет, який systemd відкриває лише для root (mozok-owner.socket).

Один рядок JSON — одне прохання, один рядок — відповідь. Сама команда — packaging/linux/mozok: малий клієнт без коду ядра,
бо root не має завантажувати нічого, що лежить у теках інших користувачів. Тексти для людини — у клієнті, звідси лише
стани й відмови. PIN іде цим каналом відкрито: інший бік — той самий комп'ютер, і слухати його може лише root.

Консоль закрили, не відповівши, — посилання більше не діє: «так» чи «ні» сказати вже нікому.
"""
from __future__ import annotations
import asyncio
import json
import socket
import struct
import sys

from . import i18n
from .owner_access import OwnerAccess, OwnerError
from .web_access import WebAccessError, lan_addresses

PATH = "/run/mozok-owner.sock"
WAIT = 5.0                          # с, скільки тримаємо прохання «чекаю», доки нічого не змінилось
UP = 20.0                           # с на те, щоб відкрити мережевий порт
NOT_UP = "Мережевий порт не відкрився. Причина — у журналі служби: journalctl -u mozok."


def peer_uid(sock) -> int:
    return struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))[1]


def is_here(ip: str) -> bool:
    """Чи це адреса самого сервера — будь-якого його інтерфейсу, зокрема моста Docker: лише до своєї адреси можна прив'язатись."""
    try:
        with socket.socket(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind((ip, 0))
        return True
    except OSError:
        return False


class OwnerConsole:
    def __init__(self, owner: OwnerAccess, journal, log, addresses=lan_addresses, uid=peer_uid):
        self.owner, self.journal, self.log, self._addresses, self._uid = owner, journal, log, addresses, uid

    async def serve(self, stop: asyncio.Event, sock) -> None:
        keep = {"cleanup_socket": False} if sys.version_info >= (3, 13) else {}      # файл сокета належить systemd
        server = await asyncio.start_unix_server(self.talk, sock=sock, limit=4096, **keep)
        try:
            await stop.wait()
        finally:
            server.close()

    async def talk(self, reader, writer) -> None:
        mine = None                               # посилання, видане саме цій консолі
        try:
            if self._uid(writer.get_extra_info("socket")) != 0:
                return
            while line := await reader.readline():
                try:
                    ask = json.loads(line)
                    if not isinstance(ask, dict):
                        raise ValueError
                except ValueError:
                    break
                lang = "en" if ask.get("lang") == "en" else "uk"
                try:
                    if ask.get("do") == "invite":
                        out, mine = await self._invite(ask)
                    else:
                        out = await self._do(ask, mine)
                except (WebAccessError, OSError) as e:
                    out = {"error": i18n.tr(str(e) if isinstance(e, WebAccessError) else "Зміну не вдалося записати. Спробуйте ще раз.", lang)}
                writer.write(json.dumps(out, ensure_ascii=False).encode() + b"\n")
                await writer.drain()
        except (ConnectionError, ValueError, asyncio.LimitOverrunError):
            pass
        finally:
            if mine is not None:
                self.owner.cancel(mine)
            writer.close()

    async def _do(self, ask: dict, mine: str | None) -> dict:
        do, owner = ask.get("do"), self.owner
        if do == "status":
            return {"pin": await asyncio.to_thread(owner.has_pin), "access": owner.web.enabled, "port": owner.web.port,
                    "owners": [{k: s[k] for k in ("name", "ip", "seen")} for s in await asyncio.to_thread(owner.web.owners)]}
        if mine is None or not owner.mine(mine):
            return {"state": "gone"}
        if do == "answer":
            said = owner.answer(str(ask.get("digits") or "").strip())
            if said == "no":
                self.journal.add("консоль", "web.owner", True, "Вхід власника відхилено в консолі")
            return {"state": said}
        if do == "wait":
            was, end = ask.get("state"), asyncio.get_running_loop().time() + WAIT
            while (got := owner.asked())["state"] == was and asyncio.get_running_loop().time() < end:
                await asyncio.sleep(0.3)
                if not owner.mine(mine):          # інша консоль видала своє: показувати її гостя тут не можна
                    return {"state": "gone"}
            if got["state"] == "claim":
                got["here"] = is_here(got["ip"])
            return got
        return {"error": "do"}

    async def _invite(self, ask: dict) -> tuple[dict, str | None]:
        owner, web = self.owner, self.owner.web
        if ask.get("window") is True:
            return await self._window(ask)
        was, reset = web.enabled, ask.get("reset") is True
        ips = await asyncio.to_thread(self._addresses)             # питає й ім'я комп'ютера, а домашній DNS буває повільний
        if not ips:
            raise OwnerError("У цього комп'ютера немає адреси в домашній мережі: посиланню нікуди вести.")
        secret = await asyncio.to_thread(owner.invite, ask.get("pin"), reset)
        if ask.get("pin") is not None:
            self.journal.add("консоль", "web.owner", True, "PIN власника змінено")
        if reset:
            self.journal.add("консоль", "web.owner", True, "Усі пристрої власника відкликано")
        if not was:
            self.journal.add("консоль", "web.access", True, "Доступ із мережі ввімкнено")
        end = asyncio.get_running_loop().time() + UP
        while not (web.listening and web.tls is not None and any(web.tls.covers(ip) for ip in ips)):
            if asyncio.get_running_loop().time() > end:
                owner.cancel(secret)
                if not was:                       # ввімкнули лише заради цього посилання
                    await asyncio.to_thread(web.configure, False)
                    self.journal.add("консоль", "web.access", True, "Доступ із мережі вимкнено: порт не відкрився")
                raise OwnerError(web.listen_error or (web.tls.error if web.tls is not None else "") or NOT_UP)
            await asyncio.sleep(0.2)
        self.journal.add("консоль", "web.owner", True, "Видано посилання для входу власника")
        return {"links": [f"https://{ip}:{web.port}/#owner={secret}" for ip in ips if web.tls.covers(ip)], "keys": web.tls.fingerprints(), "minutes": owner.minutes()}, secret

    async def _window(self, ask: dict) -> tuple[dict, str | None]:
        """Посилання для вікна на цьому ж комп'ютері (AH-322): мережа для нього не потрібна й не вмикається."""
        owner, web = self.owner, self.owner.web
        end = asyncio.get_running_loop().time() + UP
        while not (web.near_up and web.tls is not None and web.tls.context is not None):
            if asyncio.get_running_loop().time() > end:
                raise OwnerError(web.listen_error or (web.tls.error if web.tls is not None else "") or NOT_UP)
            await asyncio.sleep(0.2)
        secret = await asyncio.to_thread(owner.invite, ask.get("pin"), False, True)
        if ask.get("pin") is not None:
            self.journal.add("консоль", "web.owner", True, "PIN власника змінено")
        self.journal.add("консоль", "web.owner", True, "Видано посилання для вікна власника на цьому комп'ютері")
        return {"url": f"https://127.0.0.1:{web.port}/", "secret": secret, "ca": web.tls.fingerprints()["ca"]}, secret

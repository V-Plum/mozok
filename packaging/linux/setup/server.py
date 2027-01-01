"""Is this server fit for Mozok, and the two users it works under."""
from __future__ import annotations

import os
import pathlib
import platform
import pwd
import grp
import re
import shutil
import socket
import stat

from layout import AGENT, CORE, run
from words import Fail, t

ROOTS = "/etc/ssl/certs/ca-certificates.crt"
NEED = 2 * 2 ** 30                   # free space for the program
SYSTEMD = 249                        # Ubuntu 22.04; older ones were not tried
PORTS = (("127.0.0.1", 8787, socket.SOCK_STREAM), ("0.0.0.0", 8788, socket.SOCK_STREAM), ("0.0.0.0", 8788, socket.SOCK_DGRAM))


def check() -> None:
    """Before anything is changed."""
    if os.geteuid() != 0:
        raise Fail(t("Потрібні права root: sudo ./install", "Root is needed: sudo ./install"))
    if platform.machine() != "x86_64":
        raise Fail(t("Поки є збірка лише для x86_64, а тут ", "There is a build for x86_64 only so far, and this is ") + platform.machine())
    if not os.path.isdir("/run/systemd/system"):
        raise Fail(t("Mozok працює службою systemd, а тут її немає.", "Mozok runs as a systemd service, and there is no systemd here."))
    got = re.match(r"systemd (\d+)", run("systemctl", "--version").stdout)
    if not got or int(got[1]) < SYSTEMD:
        raise Fail(t(f"Потрібна systemd {SYSTEMD} або новіша (Ubuntu 22.04, Debian 12).", f"systemd {SYSTEMD} or newer is needed (Ubuntu 22.04, Debian 12)."))
    if not os.path.exists(ROOTS):
        raise Fail(t("Немає кореневих сертифікатів. Встановіть їх: sudo apt install ca-certificates", "There are no root certificates. Install them: sudo apt install ca-certificates"))
    space("/opt", "/var/lib")
    for d in ("/", "/opt", "/etc", "/usr/local", "/var", "/var/lib"):      # who can write there can replace the program of root
        st = os.stat(d) if os.path.isdir(d) else None
        if st and (st.st_uid or st.st_mode & stat.S_IWOTH or st.st_mode & stat.S_IWGRP and st.st_gid and d != "/usr/local"):
            raise Fail(t(f"У теку {d} може писати не лише root. Виправте: sudo chown root:root {d} && sudo chmod 755 {d}",
                         f"Not only root can write to {d}. To fix it: sudo chown root:root {d} && sudo chmod 755 {d}"))


def space(*places) -> None:
    for d in places:
        if shutil.disk_usage(d if os.path.isdir(d) else "/").free < NEED:
            raise Fail(t(f"Замало місця в {d}: потрібно 2 ГБ.", f"Not enough space in {d}: 2 GB are needed."))


def ports() -> None:
    for host, port, kind in PORTS:
        with socket.socket(socket.AF_INET, kind) as s:
            if kind == socket.SOCK_STREAM:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)      # connections that are only closing do not count
            try:
                s.bind((host, port))
            except OSError:
                raise Fail(t(f"Порт {port} зайнятий іншою програмою. Хто саме: sudo ss -tulpn", f"Port {port} is taken by another program. Which one: sudo ss -tulpn")) from None


def _user(name: str, home: pathlib.Path) -> pwd.struct_passwd:
    try:
        u = pwd.getpwnam(name)
    except KeyError:
        run("useradd", "--system", "--user-group", "--home-dir", str(home), "--shell", "/usr/sbin/nologin", name)
        u = pwd.getpwnam(name)
    if u.pw_uid == 0 or u.pw_dir != str(home) or grp.getgrgid(u.pw_gid).gr_name != name:
        raise Fail(t(f"Користувач {name} уже є, і він не від Mozok. Mozok його не чіпатиме.", f"There is already a user {name}, and it is not Mozok's. Mozok leaves it alone."))
    return u


def users() -> None:
    """The core and the agents: neither may reach what belongs to the other."""
    core, agent = _user("mozok", CORE), _user("mozok-agent", AGENT)
    for g in grp.getgrall():
        if "mozok-agent" in g.gr_mem or g.gr_gid == core.pw_gid and set(g.gr_mem) - {"mozok"}:
            raise Fail(t(f"Користувачі Mozok не можуть бути в спільній групі ({g.gr_name}).", f"Mozok's users must not share a group ({g.gr_name})."))
    if core.pw_uid == agent.pw_uid:
        raise Fail(t("mozok і mozok-agent — той самий користувач.", "mozok and mozok-agent are the same user."))

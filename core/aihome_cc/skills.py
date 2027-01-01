"""Скіли для агентів (AH-184): знання, з якими агент уміє вести дім «з коробки».

Джерело одне — `agent_kit\\skills\\<ім'я>\\SKILL.md` поруч із кодом, тож скіли оновлюються разом із Mozok. Власні й змінені
лежать у `DATA\\skills\\<ім'я>\\SKILL.md`: такий самий за назвою заступає постачений, і оновлення його не чіпає.

Як агент їх отримує:
  Claude Code — плагін `mozok` на час сесії (`--plugin-dir`), теки користувача не змінюються;
  Codex та агенти з інших комп'ютерів — інструмент MCP `mozok_guide`: ті самі тексти.
Разом зі скілами агент, якого запускає Mozok, отримує й сервер MCP Mozok (`mcp_bridge.py`), якщо його ще не зареєстровано.
"""
from __future__ import annotations
import json
import os
import pathlib
import re
import shutil
import sys
import threading

import yaml

from . import __version__, paths

SHIPPED = paths.CODE / "agent_kit" / "skills"
OWN = paths.DATA / "skills"
KIT = paths.STATE / "agent_kit"
MAX_BODY = 60_000
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
# Назви й пояснення для людини: сам скіл написано англійською, для агента.
TITLES = {
    "first-setup": ("Перше налаштування", "провести через майстер крок за кроком"),
    "install-home-assistant": ("Встановлення Home Assistant", "де його тримати, віртуальна машина, перший запуск"),
    "home-assistant": ("Стан дому", "дивитись перед відповіддю, не вгадувати id, чесно звітувати"),
    "automations": ("Автоматизації", "написати, змінити, перевірити; відомі пастки Home Assistant"),
    "diagnostics": ("Діагностика", "знайти причину до перезапуску"),
    "zigbee-mqtt": ("Zigbee і MQTT", "чому пристрої «зникли» і чого не робити"),
    "network": ("Мережа", "чому пристрій відпадає від Wi-Fi і що можна змінити"),
    "updates-restarts": ("Оновлення й перезапуски", "під наглядом, з порівнянням «до» й «після»"),
    "house-data": ("Модель будинку й дані", "звички, покриття датчиками, приватність"),
    "safety": ("Безпека", "фізичний ризик, схвалення, секрети, тести"),
    "dashboards-notifications": ("Дашборди й сповіщення", "сталі місця, повідомлення лише про важливе"),
}
_lock = threading.Lock()


class SkillError(Exception):
    """Причина, показується людині."""


def parse(text: str) -> tuple[dict, str]:
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", text, re.S)
    if not m:
        raise SkillError("Немає заголовка між рядками ---.")
    try:
        head = yaml.safe_load(m[1])
    except yaml.YAMLError as e:
        raise SkillError(f"Заголовок не читається: {e}") from None
    if not isinstance(head, dict) or not str(head.get("description") or "").strip():
        raise SkillError("У заголовку немає description: агент не знатиме, коли брати цей скіл.")
    return head, m[2]


def catalog() -> list[dict]:
    """Усі скіли: постачені й власні; власний з тією самою назвою заступає постачений."""
    out: dict[str, dict] = {}
    for root, own in ((SHIPPED, False), (OWN, True)):
        for d in sorted(root.iterdir()) if root.is_dir() else []:
            f = d / "SKILL.md"
            if not _NAME.match(d.name) or not f.is_file():
                continue
            row = {"id": d.name, "own": own, "replaces": own and d.name in out, "dir": d, "error": None, "description": ""}
            try:
                text = f.read_text(encoding="utf-8-sig")
                if len(text) > MAX_BODY:
                    raise SkillError("Текст завеликий.")
                row["description"] = str(parse(text)[0]["description"]).strip()
            except (OSError, UnicodeDecodeError, SkillError) as e:
                row["error"] = str(e)
                if own and d.name in out:           # зламаний власний не має лишити агента без постаченого
                    out[d.name]["error"] = f"Ваша версія не читається: {e}"
                    continue
            out[d.name] = row
    return list(out.values())


def guide(topic: str | None) -> dict:
    rows = [r for r in catalog() if r["description"]]
    if not topic:
        return {"topics": [{"topic": r["id"], "when": r["description"]} for r in rows],
                "hint": "Прочитайте потрібну тему через topic до першої дії в ній. safety — до будь-якої дії в домі."}
    r = next((r for r in rows if r["id"] == topic), None)
    if r is None:
        raise SkillError(f"Теми «{topic}» немає. Є: " + ", ".join(r["id"] for r in rows))
    return {"topic": topic, "text": parse((r["dir"] / "SKILL.md").read_text(encoding="utf-8-sig"))[1].strip()}


def build() -> pathlib.Path:
    """Зібрати теку плагіна для Claude Code з чинних скілів. Незмінені файли не переписуються: сесії читають їх наживо."""
    root = KIT / "mozok"
    with _lock:
        want: dict[str, bytes] = {".claude-plugin/plugin.json": json.dumps(
            {"name": "mozok", "version": __version__, "description": "Mozok: how to run this home through Home Assistant."}, indent=1).encode()}
        for r in catalog():
            if r["description"]:
                for f in r["dir"].rglob("*"):
                    if f.is_file() and f.stat().st_size < 1_000_000:
                        want[f"skills/{r['id']}/{f.relative_to(r['dir']).as_posix()}"] = f.read_bytes()
        for f in list(root.rglob("*")) if root.is_dir() else []:
            if f.is_file() and f.relative_to(root).as_posix() not in want:
                f.unlink(missing_ok=True)
        for rel, data in want.items():
            p = root / rel
            if not p.is_file() or p.read_bytes() != data:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
        for d in list((root / "skills").iterdir()) if (root / "skills").is_dir() else []:
            if not (d / "SKILL.md").is_file():
                shutil.rmtree(d, ignore_errors=True)
    return root


def bridge(core_url: str, agent: str, token_file: str = "") -> dict:
    """Опис сервера MCP Mozok для агента, якого запускає Mozok. Токена тут немає — лише шлях до нього."""
    exe = pathlib.Path(sys.executable).with_name("python.exe")
    return {"command": str(exe if exe.exists() else sys.executable), "args": [str(pathlib.Path(__file__).with_name("mcp_bridge.py"))],
            "env": {"MOZOK_CORE": core_url, "MOZOK_AGENT": agent, "MOZOK_AGENT_TOKEN_FILE": token_file or str(paths.STATE / "agent_token")}}


def codex_mcp(b: dict) -> list[str]:
    """Сервер MCP Mozok прапорцями Codex; b — опис із bridge()."""
    q = lambda v: json.dumps(v, ensure_ascii=True)       # рядок і список JSON — чинний TOML
    env = "{" + ", ".join(f"{k} = {q(v)}" for k, v in b["env"].items()) + "}"
    return ["-c", f"mcp_servers.mozok.command={q(b['command'])}", "-c", f"mcp_servers.mozok.args={q(b['args'])}", "-c", f"mcp_servers.mozok.env={env}"]


def built_files() -> dict[str, bytes]:
    """Зібрана тека плагіна як {шлях: вміст} — для агентів, які живуть під іншим користувачем (AH-321)."""
    root = build()
    return {f.relative_to(root).as_posix(): f.read_bytes() for f in root.rglob("*") if f.is_file()}


def registered() -> bool:
    """Чи користувач уже зареєстрував сервер MCP цього Mozok у Claude Code: двічі ті самі інструменти не потрібні."""
    base = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~"))
    ours = {str((d / "mcp_server.py").resolve()).lower() for d in (paths.CODE, paths.DATA)}
    try:
        servers = json.loads((base / ".claude.json").read_text(encoding="utf-8")).get("mcpServers") or {}
        return any(str(pathlib.Path(a).resolve()).lower() in ours for s in servers.values() for a in s.get("args") or [] if str(a).endswith("mcp_server.py"))
    except (OSError, ValueError, AttributeError, TypeError):
        return False


class AgentKit:
    """Що Mozok додає агентам, яких запускає. Вимикається в налаштуваннях; діє з наступного запуску сесії."""

    def __init__(self, config, log, core_url: str, is_registered=registered):
        self.config, self.log, self.core_url, self._registered = config, log, core_url, is_registered
        self.place = None                        # AH-321: agent_place.Place, коли агенти живуть окремо від ядра

    def make_ready(self) -> None:
        """Перед запуском агента, що живе окремо: його токен і скіли — на його боці. OSError — служба не відповіла."""
        from . import agent_gateway
        self.place.ready(agent_gateway.load_agent_token(), built_files() if self.enabled() else None)

    def enabled(self) -> bool:
        return bool(self.config.get("agents.skills", True))

    def set_enabled(self, on: bool) -> dict:
        self.config.set("agents.skills", bool(on))
        return self.describe()

    def servers(self, agent: str) -> dict:
        return {} if self._registered() else {"mozok": self.bridge(agent)}

    def bridge(self, agent: str) -> dict:
        return bridge(self.core_url, agent, self.place.token_file if self.place is not None else "")

    def claude_args(self, agent: str = "Claude Code", mcp_file: pathlib.Path | None = None) -> list[str]:
        """Прапорці для claude. mcp_file=None — сервер MCP додає той, хто запускає (розмови мають власний файл)."""
        try:
            out = ["--plugin-dir", str(build()) if self.place is None else self.place.kit_folder] if self.enabled() else []
            servers = self.servers(agent)
            if servers:
                if mcp_file is not None:
                    mcp_file.parent.mkdir(parents=True, exist_ok=True)
                    mcp_file.write_text(json.dumps({"mcpServers": servers}, ensure_ascii=False), encoding="utf-8")
                    out += ["--mcp-config", str(mcp_file)]
                out += ["--allowedTools=mcp__mozok"]     # дозволи тримає шлюз Mozok: вдруге в терміналі не питаємо
            return out
        except Exception as e:                  # noqa: BLE001 — без скілів агент усе одно має запуститись
            self.log.warning("скіли: не підготувались: %r", e)
            return []

    def codex_args(self) -> list[str]:
        """Codex не має прапорця для теки скілів: отримує сервер MCP, а тексти читає через mozok_guide."""
        return codex_mcp(self.bridge("Codex"))

    def describe(self) -> dict:
        rows = [{"id": r["id"], "title": TITLES[r["id"]][0] if r["id"] in TITLES else r["id"], "own": r["own"], "replaces": r["replaces"], "error": r["error"],
                 "summary": TITLES[r["id"]][1] if r["id"] in TITLES and not r["own"] else r["description"][:200]} for r in catalog()]
        return {"enabled": self.enabled(), "folder": str(OWN), "skills": rows}

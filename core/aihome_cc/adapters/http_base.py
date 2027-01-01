"""Спільні сталі, тексти відмов і відповідь JSON для всіх розділів API."""
from __future__ import annotations

from starlette.responses import JSONResponse

from .. import safe_json

# Походження сторінки застосунку (Tauri на Windows / macOS+Linux) і сервера розробки.
ORIGINS = ["http://tauri.localhost", "tauri://localhost", "http://127.0.0.1:1420",
           "http://localhost:1420"]
PUSH_SEC = 2.0
PING_SEC = 10.0      # мовчати довше не можна: сторінка вважає тихе з'єднання мертвим
COOKIE = "mozok_session"
COOKIE_TLS = "__Host-mozok_session"      # ключ, виданий шифрованим каналом: браузер не віддасть його без шифрування (AH-187)
COOKIE_AGE = 90 * 86400
DEVICE_KEY = "x-mozok-device"            # друга половина ключа пристрою (AH-317); для WebSocket — у переліку протоколів після WS_NAME
WS_NAME = "mozok"
OWNER_OPEN = "x-mozok-owner"            # ключ прав, відкритих PIN-ом власника (AH-317)
POLL = "x-mozok-poll"                   # запит шле таймер сторінки, а не людина: прав власника він не подовжує
VIEW_ONLY = "Цей пристрій під'єднано лише для перегляду. Дозволити дії можна на комп'ютері з Mozok або з пристрою власника: Налаштування → Доступ із мережі."
LOCAL_ONLY = "Це доступно лише у вікні застосунку на самому комп'ютері."
OWNER_DEVICE = "Це доступно лише з пристрою власника. Увійти власником: sudo mozok owner у консолі сервера."
NEED_PIN = "Для цієї зміни потрібен PIN власника."
AGENTS_OFF = "Агентів у цьому Mozok вимкнено (agents.enabled у налаштуваннях ядра)."


def agents_off(facade) -> str:
    """Чому агентів немає: у цій системі їх не можна пускати (AH-321) або їх вимкнено в налаштуваннях."""
    return getattr(facade, "agents_why", "") or AGENTS_OFF
# Без агентів (agents.enabled: false): усе, що запускає Claude Code, хост терміналів чи читає їхні налаштування.
AGENT_WRITES = ("/api/v1/agents", "/api/v1/chats", "/api/v1/memory", "/api/v1/errands", "/api/v1/roles", "/api/v1/board", "/api/v1/opinion", "/api/v1/mentions", "/api/v1/updates/review", "/api/v1/voice/turn")
AGENT_ALL = ("/api/v1/mcp",)
AGENT_SETUP = ("assistant_plugin", "terminal", "host_start", "chat")     # кроки майстра, що запускають агента чи пишуть у його налаштування


def agent_path(path: str, method: str) -> bool:
    """Чи цей запит без агентів неможливий: зміни в розділах агентів і будь-який запит до їхніх серверів MCP."""
    under = lambda roots: any(path == r or path.startswith(r + "/") for r in roots)   # noqa: E731
    return under(AGENT_ALL) or (method not in ("GET", "HEAD") and under(AGENT_WRITES))


NO_AGENTS = "Цей пристрій не має права на розмови й термінал агентів. Дати його можна на комп'ютері з Mozok або з пристрою власника: Налаштування → Доступ із мережі."
FULL_ONLY = "Для цього потрібен повний рівень пристрою. Дати його можна на комп'ютері з Mozok або з пристрою власника: Налаштування → Доступ із мережі."
ASK_ONLY = "Цей пристрій під'єднано лише для запитань до агента. Змінити рівень можна на комп'ютері з Mozok або з пристрою власника: Налаштування → Доступ із мережі."
# Рядки журналу з назвами розмов, доручень і сесій агентів: пристрій без повного рівня їх не бачить (AH-257).
AGENT_ROWS = ("failed.agent_send", "failed.board_", "board.", "chats.", "memory.", "errand.", "errands.", "agents.", "roles.", "updates.review")
LEVEL_TEXT = {"view": "лише перегляд", "act": "перегляд і дії", "full": "повний контроль, з розмовами й терміналом агентів",
              "ask": "лише стан і запитання до агента"}
DISK_FAILED = "Зміну не вдалося записати. Спробуйте ще раз."
OWNER_ONLY = "Зміни приймаються лише з вікна Mozok: токена з файлу для цього не досить."


def _num(v, default):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


class _Json(JSONResponse):
    raw = None

    def __init__(self, content, *a, **k):
        self.raw = content
        super().__init__(content, *a, **k)

    def render(self, content) -> bytes:
        return safe_json.dumps(content)


OPEN_READ_DAYS = 7          # скільки старі споживачі ще читають стан без токена після оновлення ядра (AH-255)

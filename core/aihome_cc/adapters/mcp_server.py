"""MCP-адаптер (in-daemon) — НЕ використовується: MCP виставляється ОКРЕМИМ
standalone-сервером `control-center\\mcp_server.py` (stdio/http проксі до HTTP-API
ядра), бо агент-рантайми спавнять MCP-сервер самі, а не під'єднуються в демон.

Реалізовано+протестовано 2026-08-31: `mcp_server.py` (MCPServer 2.x) з інструментами
get_status / get_telemetry / house_health. Цей in-daemon клас лишається вимкненим
(mcp.enabled=false) — тримаємо на випадок, якщо колись знадобиться MCP-ендпойнт
ПРЯМО в демоні (streamable-http), без окремого процесу.
"""
from __future__ import annotations

from ..facade import ServiceFacade


class McpServer:
    def __init__(self, facade: ServiceFacade, log, enabled: bool = False):
        self.facade = facade
        self.log = log
        self.enabled = enabled

    def start(self):
        if not self.enabled:
            self.log.info("MCP-адаптер вимкнено (скелет наступної фази)")
            return
        self.log.warning("MCP увімкнено в конфізі, але сервер ще не реалізовано "
                         "(потрібен пакет `mcp`) — пропускаю")

    def stop(self):
        pass

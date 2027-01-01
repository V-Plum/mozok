"""Розділи інструментів шлюзу агентів: який модуль відповідає за який інструмент і як його кликати.

Кожен розділ сам описує свої інструменти (перелік `MCP_TOOLS`) і тримає свої межі; шлюз (`agent_gateway.py`) лише
знаходить розділ за назвою інструмента. Новий розділ — рядок у PARTS, а не ще одна гілка в шлюзі.
"""
from __future__ import annotations

from . import adapt, board, board_mcp, data, eyes, ha_ops, ha_tools, network, network_mcp, onboarding, setup_mcp
from .network_error import NetError
from .routers import RouterError


class Part:
    """tools — каталог розділу; errors — його відмови, чий текст має дійти до агента; names — як у модулі звуться дії;
    named — читання теж залежить від того, хто питає."""

    def __init__(self, module, tools: dict, errors, names: dict | None = None, of=None, named: bool = False):
        self.module, self.tools, self.errors, self._of, self.named = module, tools, errors, of, named
        self._names = names or {"read": "mcp_read", "plan": "mcp_plan", "execute": "mcp_execute"}

    def call(self, what: str, facade, *a):
        """Дія береться з модуля під час виклику. `of` — розділ, чиї дії живуть в об'єкті фасаду, а не в модулі."""
        if self._of is not None:
            return getattr(self._of(facade), self._names[what])(*a)
        return getattr(self.module, self._names[what])(facade, *a)


PARTS = (
    Part(data, data.GATEWAY_TOOLS, data.DataError,                    # AH-172: модель будинку, колектор, база
         {"read": "gateway_read", "plan": "gateway_plan", "execute": "gateway_execute"}),
    Part(ha_tools, ha_tools.MCP_TOOLS, ha_tools.HaToolError),         # AH-184: стани, історія, автоматизації
    Part(eyes, eyes.MCP_TOOLS, eyes.EyesError),                       # AH-230: кадр камери, дашборд, вікно Mozok
    Part(network, network_mcp.TOOLS, (NetError, RouterError),      # AH-181: мережа дому
         {"read": "read", "plan": "plan", "execute": "execute"}, of=lambda f: f.network),
    Part(setup_mcp, setup_mcp.MCP_TOOLS, onboarding.ERRORS),        # AH-183: майстер першого запуску
    Part(adapt, adapt.MCP_TOOLS, (adapt.AdaptError, ha_tools.HaToolError)),    # AH-197: шар адаптації
    Part(ha_ops, ha_ops.MCP_TOOLS, ha_ops.OpsError),                  # AH-171: оновлення й перезапуски під наглядом
    Part(board_mcp, board_mcp.MCP_TOOLS, board.BoardError, named=True),      # AH-234: дошка доручень
)


def find(tool: str) -> Part | None:
    return next((p for p in PARTS if tool in p.tools), None)

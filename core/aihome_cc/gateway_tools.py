"""Каталог інструментів шлюзу агентів: опис для агента й схема параметрів. Розділи (gateway_parts.py) описують свої самі."""
from __future__ import annotations
from . import gateway_parts as parts

# Каталог інструментів: опис для агента й схема параметрів. Рівень ризику виклику рахує _plan().
TOOLS: dict[str, dict] = {
    "state": {"read": True, "description": "Загальний стан дому й системи: групи перевірок, проблеми, Mute, запити, що чекають схвалення.",
              "params": {}},
    "checks_list": {"read": True, "description": "Перевірки вартового: назва, чи ввімкнена, останній результат.", "params": {}},
    "actions_list": {"read": True, "description": "Дії, які можна виконати через action_run, з рівнем ризику кожної.", "params": {}},
    "jobs_list": {"read": True, "description": "Завдання за розкладом і пастки: стан, розклад, пауза, рівень ризику.", "params": {}},
    "job_log": {"read": True, "description": "Останні рядки журналу завдання.",
                "params": {"id": "string", "lines": "integer?"}},
    "journal": {"read": True, "description": "Журнал дій: хто, що, коли, з яким результатом. ok: true — виконано, false — не вдалося, null — невідомо (ядро перезапустилось під час дії): перевірте стан, перш ніж повторювати.", "params": {"limit": "integer?"}},
    "agents_list": {"read": True, "description": "Сесії агентів у Mozok: назва, провайдер, чи жива, чи зайнята.", "params": {}},
    "approval_status": {"read": True, "description": "Стан запиту на схвалення за його id: pending, approved (дозволено, саме виконується), done, failed, denied, expired, unknown (ядро перезапустилось під час дії: невідомо, чи вона виконалась, — перевірте стан, не повторюйте наосліп).",
                        "params": {"id": "string"}},
    "action_run": {"description": "Виконати дію з реєстру (id з actions_list). safe — одразу; confirm — запит на схвалення власнику.",
                   "params": {"id": "string", "params": "object?"}},
    "job_run": {"description": "Запустити завдання зараз (id з jobs_list). Рівень ризику — як у завдання.",
                "params": {"id": "string"}},
    "job_pause": {"description": "Поставити завдання на паузу або зняти з неї. Пауза завжди потребує схвалення.",
                  "params": {"id": "string", "paused": "boolean"}},
    "notifications_mute": {"description": "Mute сповіщень: minutes = N хвилин (1…10080), 0 — до скасування, null — зняти. "
                                          "Вмикання потребує схвалення, зняття — ні.",
                           "params": {"minutes": "number|null"}},
    "check_set": {"description": "Увімкнути перевірку вартового або поставити її на паузу (пауза потребує схвалення).",
                  "params": {"id": "string", "enabled": "boolean"}},
    "agent_send": {"description": "Написати в сесію агента в Mozok (id з agents_list): текст набирається в її термінал і "
                                  "надсилається. Завжди потребує схвалення.",
                   "params": {"session": "string", "text": "string"}},
}
TOOLS["guide"] = {"read": True, "description": "Довідник: як вести цей дім через Mozok — автоматизації, діагностика, Zigbee, оновлення, безпека. Без topic — "
                                               "перелік тем. Читайте тему до першої дії в ній.", "params": {"topic": "string?"}}
TOOLS["dry_run"] = {"read": True, "description": "Що сталося б: перевірити виклик іншого інструмента, нічого не виконуючи й не турбуючи власника. tool — назва "
                                                 "інструмента, args — його параметри. Відповідь: пройшов би він межі Mozok, чи питав би власника (ask) чи виконався одразу (run), і наслідки за чинним станом.",
                    "params": {"tool": "string", "args": "object?"}}
for _p in parts.PARTS:                    # каталоги розділів: кожен модуль описує свої інструменти сам (gateway_parts.py)
    TOOLS.update(_p.tools)

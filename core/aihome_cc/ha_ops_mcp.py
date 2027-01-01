"""Прогони Home Assistant для агентів: інструменти MCP, їх план для запиту власнику й виконання."""
from __future__ import annotations

from .ha_ops_base import KEEP_RUNS, OpsError

# Каталог підхоплює шлюз агентів (agent_gateway.TOOLS). Рівень ризику — поле `risk` плану (для людини діє `ask`, AH-242):
# confirm → запит на схвалення власнику; dangerous (ядро HA, ОС, Supervisor, хост, цей комп'ютер) агентам
# недоступне взагалі. Прошивок пристроїв тут немає: ні в переліку, ні у встановленні.
MCP_TOOLS: dict[str, dict] = {
    "updates_list": {"read": True, "description": "Оновлення Home Assistant: система, додатки й інтеграції — встановлена й нова версія, "
                                                  "чи є оновлення. Прошивки пристроїв не показуються й не встановлюються.",
                     "params": {"refresh": "boolean?"}},
    "ops_status": {"read": True, "description": "Контрольовані прогони (оновлення й перезапуски): поточний із кроками та історія з підсумками "
                                                "й порівнянням «до» й «після»: groups — недоступне за інтеграціями, stuck — id інтеграцій, що не піднялись (ціль для restart).", "params": {"limit": "integer?"}},
    "restart_targets": {"read": True, "description": "Що можна перезапустити через restart: додатки Home Assistant (slug) та інтеграції (id).",
                        "params": {}},
    "update_install": {"description": "Встановити оновлення (entity з updates_list) під наглядом: знімок стану, вікно тиші, встановлення, "
                                      "очікування, порівняння. Додатки й інтеграції — зі схваленням власника; ядро, ОС і Supervisor — "
                                      "лише власник у застосунку.",
                       "params": {"entity": "string"}},
    "update_review": {"description": "Зберегти висновок про оновлення (entity з updates_list) для власника: risk = low | medium | high; "
                                     "needed = yes | optional | no (чи потрібне цьому дому); advice = now | backup_first | wait | skip; "
                                     "why — чому ризик такий; benefit — користь; where — де нове застосувати. Кожен текст — один "
                                     "короткий рядок. version — нова версія, яку ви розбирали (з довідки чи updates_list); якщо вона вже "
                                     "інша, висновок не збережеться. Нічого не встановлює; висновок видно біля оновлення, доки версія та сама.",
                      "params": {"entity": "string", "version": "string", "risk": "string", "needed": "string", "advice": "string", "why": "string",
                                 "benefit": "string?", "where": "string?"}},
    "restart": {"description": "Перезапуск під наглядом: kind = core (Home Assistant), addon (target = slug), entry (інтеграція, target = id) — "
                               "зі схваленням власника. host і pc — лише власник у застосунку.",
                "params": {"kind": "string", "target": "string?"}},
}


def _arg(args: dict, key: str, optional: bool = False) -> str:
    v = args.get(key)
    if v is None and optional:
        return ""
    if not isinstance(v, str) or not v.strip() or len(v) > 200:
        raise OpsError(f"Параметр «{key}»: потрібен непорожній рядок.")
    return v.strip()


def _brief(run: dict | None) -> dict | None:
    """Прогін для агента: сутності вже є в newly_unavailable, тож у групах досить їхньої кількості."""
    rep = (run or {}).get("report")
    if not rep or not rep.get("groups"):
        return run
    return dict(run, report=dict(rep, groups=[{**{k: v for k, v in g.items() if k != "entities"}, "n": len(g["entities"])} for g in rep["groups"]]))


def mcp_read(facade, tool: str, args: dict):
    if tool == "updates_list":
        if not isinstance(args.get("refresh", False), bool):
            raise OpsError("Параметр «refresh»: потрібно true або false.")
        d = facade.updates.describe(bool(args.get("refresh")))
        keep = ("id", "name", "kind", "available", "unavailable", "installed", "latest", "auto", "in_progress", "url", "summary", "restart_after")
        items = [{k: x.get(k) for k in keep} for x in d["items"] if x["kind"] != "firmware"]
        return {"items": items, "available": sum(1 for x in items if x["available"]), "at": d.get("at"), "error": d.get("error") or "",
                # оновлення не завершене, доки Home Assistant не перезапущено: restart (kind=core), зі згодою власника
                "restart_pending": [x["name"] for x in (d.get("restart") or {}).get("for") or []],
                "firmware_hidden": sum(1 for x in d["items"] if x["kind"] == "firmware")}
    if tool == "ops_status":
        limit = args.get("limit", 5)
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise OpsError("Параметр «limit»: ціле число.")
        d = facade.ops.describe()
        return {"current": _brief(d["current"]), "runs": [_brief(r) for r in d["runs"][:max(1, min(limit, KEEP_RUNS))]]}
    if tool == "restart_targets":
        return facade.ops.targets()
    raise OpsError(f"Інструмента «{tool}» немає.")


def _mcp_plan(facade, tool: str, args: dict) -> dict:
    if tool == "update_install":
        return facade.ops.plan_update(_arg(args, "entity"))
    kind = _arg(args, "kind")
    return facade.ops.plan_restart(kind, _arg(args, "target", optional=kind not in ("addon", "entry")))


def mcp_plan(facade, tool: str, args: dict) -> tuple[dict, str, str, str, str]:
    """(чисті параметри, risk, назва, ціль, пояснення) — у тому вигляді, як їх чекає шлюз агентів."""
    if tool == "update_review":          # лише запис думки агента поруч з оновленням: нічого не встановлює й не змінює
        from . import update_review as review
        try:
            item = review.find(facade, _arg(args, "entity"))
            return ({"entity": item["id"], "version": review.same_version(item, args.get("version")), **review.clean(args)}, "safe", "Висновок про оновлення", str(item.get("name") or item["id"])[:80],
                    "Агент зберігає свою оцінку оновлення; саме оновлення не запускається.")
        except review.ReviewError as e:
            raise OpsError(str(e)) from None
    plan = _mcp_plan(facade, tool, args)
    if tool == "update_install":
        clean = {"entity": plan["entity"], "to": plan["to"]}      # дозволяють саме цю версію (AH-340)
        summary = (f"Оновлення {plan['from']} → {plan['to']} під наглядом: знімок стану, вікно тиші, встановлення"
                   + (" з бекапом перед ним" if plan.get("backup") else "") + ", очікування й порівняння «до» й «після».")
    else:
        clean = {"kind": plan["kind"]} | ({"target": plan.get("slug") or plan.get("entry")} if plan["kind"] in ("addon", "entry") else {})
        summary = ("Перезапуск під наглядом: знімок стану, перевірка конфігурації, вікно тиші, перезапуск, очікування й порівняння. "
                   "Home Assistant буде недоступний кілька хвилин." if plan["kind"] == "core"
                   else "Перезапуск під наглядом: знімок стану, дія, очікування й порівняння «до» й «після».")
    return clean, plan["risk"], plan["title"], plan["target"], summary


def mcp_execute(facade, tool: str, args: dict, actor: str) -> str:
    """Після схвалення: план будується ЗАНОВО з зафіксованих параметрів — якщо за цей час дія стала
    небезпечною чи неможливою (оновлення вже стоїть, інший прогін триває), вона не запуститься."""
    if tool == "update_review":
        from . import update_review as review
        try:
            rec = facade.reviews.save(args["entity"], args, actor)
        except review.ReviewError as e:
            raise OpsError(str(e)) from None
        # У журнал — лише назва й значення з переліків: вільний текст агента інші агенти з журналу читати не мають.
        facade.journal.add(actor, "updates.verdict", True, f"Висновок про оновлення {args['entity']} {rec['version']}: "
                           f"ризик {rec['risk']}, потрібне {rec['needed']}, порада {rec['advice']}")
        return f"Висновок збережено для версії {rec['version']}: власник бачить його біля оновлення в Mozok."
    plan = _mcp_plan(facade, tool, args)
    if plan["risk"] == "dangerous":
        raise OpsError("Ця дія небезпечна й агентам недоступна: її виконує лише власник у Mozok.")
    if tool == "update_install" and plan["to"] != args.get("to"):      # поки запит чекав, вийшла ще новіша: її власник не бачив
        raise OpsError("Відколи запит створено, нова версія змінилась: дозволяли іншу. Попросіть ще раз.")
    run = facade.ops.start(plan, actor)
    return f"Прогін розпочато: {plan['title']} — {plan['target']} ({run['id']}). Перебіг і підсумок — ops_status."

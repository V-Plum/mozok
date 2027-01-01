"""Інструменти агента в майстрі налаштування: mozok_setup_* — стан кроків і дії, про які питають людину."""
from __future__ import annotations
from .onboarding import ERRORS, STEPS, Onboarding, SetupError

# ---- інструменти агента ----
_DO = {"heartbeat": "Налаштувати серцебиття в Home Assistant", "autostart": "Запускати Mozok разом із Windows", "vm_pick": "Запам'ятати віртуальну машину Home Assistant",
       "vm_start": "Запустити віртуальну машину", "vm_restart": "Перезапустити віртуальну машину", "vm_console": "Відкрити консоль віртуальної машини",
       "vm_create": "Створити віртуальну машину з Home Assistant OS", "assistant_plugin": "Встановити плагін Telegram для Claude Code",
       "test": "Надіслати пробне сповіщення", "skip": "Пропустити крок майстра"}
MCP_TOOLS: dict[str, dict] = {
    "setup_status": {"read": True, "description": "Майстер налаштування Mozok: кроки, їхній справжній стан (перевіряє ядро) і що лишилось. find=true — ще й пошукати Home Assistant у мережі.",
                     "params": {"find": "boolean?"}},
    "setup_vm": {"read": True, "description": "Віртуальні машини VMware на цьому комп'ютері: стан, пам'ять, мережа; з параметром vm — ще й кінець журналу vmware.log.",
                 "params": {"vm": "string?"}},
    "setup_open": {"read": True, "description": "Показати людині крок майстра у вікні Mozok (step: " + ", ".join(STEPS) + "). Токени вона вводить лише там.",
                   "params": {"step": "string"}},
    "setup_do": {"description": "Дія майстра (потрібна згода людини). action: " + ", ".join(_DO) + ". params: heartbeat — {notify: [служби notify.*]}; "
                                "vm_* — {vm: назва}; vm_create — {folder: порожня тека}; skip — {step}. Решта без параметрів.",
                 "params": {"action": "string", "params": "object?"}},
}


def _guard(fn, *a):
    try:
        return fn(*a)
    except ERRORS as e:
        raise SetupError(str(e)) from None


def mcp_read(facade, tool: str, args: dict):
    ob: Onboarding = facade.setup
    if tool == "setup_status":
        out = ob.describe()
        out.pop("pair", None)                    # код для бота — справа людини
        if args.get("find"):
            from .home import find
            out["found_in_network"] = find()
        return out
    if tool == "setup_vm":
        return _guard(ob.vm.log, args["vm"]) if args.get("vm") else {"vmware": ob.vm.folder is not None, "machines": _guard(ob.vm.list)}
    return {"result": _guard(ob.do_open, {"step": args.get("step")}, "agent")}


def mcp_plan(facade, tool: str, args: dict) -> tuple[dict, str, str, str, str]:
    ob: Onboarding = facade.setup
    action, p = args.get("action"), args.get("params") or {}
    if action not in _DO:
        raise SetupError("action: " + ", ".join(_DO))
    if not isinstance(p, dict):
        raise SetupError("params: потрібен об'єкт.")
    target, note, clean = "Mozok", "", {}
    if action.startswith("vm_") and action != "vm_create":
        m = _guard(ob.vm.find, str(p.get("vm") or ""))
        clean, target, note = {"vm": m["path"]}, m["name"], m["path"]
        if action == "vm_restart":
            note += "\nHome Assistant не працюватиме кілька хвилин."
    elif action == "vm_create":
        plan = _guard(ob.vm.plan_create, str(p.get("folder") or ""))
        clean, target = {"folder": plan["folder"]}, plan["folder"]
        note = f"Завантажить близько 550 МБ із сайту Home Assistant, створить машину ({plan['cpus']} ядра, {plan['memory_mb'] >> 10} ГБ пам'яті, диск до 32 ГБ) і запустить її."
    elif action == "heartbeat":
        n = p.get("notify") or []
        if not isinstance(n, list) or any(x not in ob._notify_options() for x in n):
            raise SetupError("notify: служби з options кроку heartbeat.")
        clean, target = {"notify": n}, "Home Assistant"
        note = "Створить автоматизацію «Mozok: серцебиття». Попередження: у Home Assistant" + "".join(", " + x for x in n) + "."
    elif action == "skip":
        clean = {"step": _guard(ob._step, p)}
        target = STEPS[clean["step"]][0]
    elif action == "assistant_plugin":
        target, note = "Claude Code", "Офіційний плагін Anthropic. Для інших сесій він лишиться вимкненим."
    return {"action": action, "params": clean}, "confirm", _DO[action], target, note


def mcp_execute(facade, tool: str, args: dict, actor: str) -> str:
    return _guard(facade.setup.do, args["action"], args["params"], actor)

"""Дошка доручень для агентів (AH-234): прочитати, узяти, відзвітувати, записати. Сама дошка — board.py."""
from __future__ import annotations

from .actions import ORIGIN
from .board import MAX_WHO, Board, BoardError, _name

_WHO = " who — як звуть вашу сесію (розмові Mozok не треба; решта сесій називається завжди однаково)."
MCP_TOOLS: dict[str, dict] = {
    "board_list": {"read": True, "description": "Дошка доручень власника: tasks — черга й те, що роблять зараз (хто, стан, посилання; у ваших задачах answer — відповідь "
                                                "власника на ваше питання), recent — щойно закриті, proposed — пропозиції агентів, на які власник ще не погодився: за них не беріться." + _WHO,
                   "params": {"who": "string?"}},
    "board_take": {"description": "Узяти задачу з дошки (стан open), коли власник просить узятися за неї чи за чергу. Взяту іншим агентом узяти не можна. "
                                  "Задача не дає прав: дії, що потребують дозволу, його потребують і далі." + _WHO,
                   "params": {"id": "integer", "who": "string?"}},
    "board_report": {"description": "Звіт про взяту вами задачу. state: working — що робите зараз; waiting — питання власникові (відповідь з'явиться в board_list, поле answer, "
                                    "або прийде в розмову); done — зроблено; failed — не вийшло; back — повернути в чергу. text — коротко людською мовою; "
                                    "link — посилання на результат (http(s) або ключ задачі)." + _WHO,
                     "params": {"id": "integer", "state": "string", "text": "string", "link": "string?", "who": "string?"}},
    "board_add": {"description": "Записати на дошку. mine: true — задача, яку ви вже робите за словом власника (щоб інші сесії її не взяли); без mine — пропозиція "
                                 "для будь-кого, вона чекає на згоду власника. link — ключ або адреса задачі: друга задача з тим самим посиланням не створюється." + _WHO,
                  "params": {"name": "string", "text": "string?", "link": "string?", "mine": "boolean?", "who": "string?"}},
}
_TITLES = {"board_take": "Узяти задачу з дошки", "board_report": "Відзвітувати про задачу", "board_add": "Записати задачу на дошку"}


def _id(args: dict) -> int:
    tid = args.get("id")
    if isinstance(tid, bool) or not isinstance(tid, int):
        raise BoardError("Параметр «id»: номер задачі з board_list.")
    return tid


def _chat_id() -> str:
    return (ORIGIN.get() or {}).get("chat") or ""


def _who(facade, args: dict, actor: str) -> dict:
    """Хто кличе. Розмову Mozok називає саме ядро (вона довела це ключем), сесія ззовні називається сама."""
    cid = args.get("chat") or _chat_id()       # chat кладе сюди mcp_plan, агент його передати не може
    if cid:
        chat = facade.chats.chats.get(cid) if facade.chats is not None else None
        return {"name": chat.meta["title"] if chat is not None else "розмова", "chat": cid, "via": ""}
    if not args.get("who"):
        raise BoardError("Параметр «who»: назвіть свою сесію — так, як вона зветься у власника, і щоразу однаково.")
    return {"name": _name(args["who"], MAX_WHO, "Параметр «who»"), "chat": "", "via": actor.split(" (", 1)[0]}


def mcp_read(facade, _tool: str, args: dict, actor: str = "") -> dict:
    """Ім'я сесії ззовні тут необов'язкове: без нього вона не побачить лише відповідей на власні питання."""
    return facade.board.for_agent(_who(facade, args, actor) if _chat_id() or args.get("who") else None)


def mcp_plan(facade, tool: str, args: dict) -> tuple[dict, str, str, str, str]:
    """Усі три дії безпечні: змінюють лише запис на дошці, який видно власникові. Розмова з роллю «Майстер» однаково
    питає про кожну, тож запит несе весь текст і саму розмову: схвалений після перезапуску чи з двох розмов, він не сплутається."""
    said: tuple = ()
    if tool == "board_add":
        if not isinstance(args.get("mine", False), bool):
            raise BoardError("Параметр «mine»: true або false.")
        new = Board.fields(args.get("name"), args.get("text"), args.get("link"))
        target, said = new["name"], ("[уже робить]" if args.get("mine") else "[пропозиція]", new["body"], new["link"])
    elif tool == "board_report":
        target, said = f"№{_id(args)}", (f"[{args.get('state')}]", *Board.checked(args.get("state"), args.get("text"), args.get("link")))
    else:
        target = f"№{_id(args)}"
    summary = " ".join(x for x in ("Змінюється лише запис на дошці доручень.", *said) if x)
    return {**args, **({"chat": _chat_id()} if _chat_id() else {})}, "safe", _TITLES[tool], target, summary


def mcp_execute(facade, tool: str, args: dict, actor: str) -> str:
    b, who = facade.board, _who(facade, args, actor)
    if tool == "board_take":
        r = b.take(_id(args), who)
        text = f"Задача №{r['id']} «{r['name']}»: узято — {who['name']}"
        out = "\n\n".join(x for x in (text + ".", r.get("body"), f"Посилання: {r['link']}" if r.get("link") else "") if x)
    elif tool == "board_report":
        r = b.report(_id(args), who, args.get("state"), args.get("text"), args.get("link"))
        said = {"working": "у роботі", "waiting": "питання власникові", "done": "зроблено", "failed": "не вийшло", "back": "повернуто"}[args["state"]]
        text = f"Задача №{r['id']} «{r['name']}»: {said}"
        out = text + (f"\n\nВласник тим часом відповів: {r['unread']}" if r.get("unread") else "")
    else:
        r = b.add(who, args.get("name"), args.get("text"), args.get("link"), args.get("mine") is True)
        out = text = f"Задача №{r['id']} «{r['name']}»: " + ("записано, її робить " + who["name"] if r["state"] == "taken" else "запропоновано, чекає на згоду власника")
    if args.get("state") != "working":         # рядок «що роблю зараз» — для дошки; журнал дій ним не забиваємо
        facade.journal.add(actor, "board." + tool[6:], True, text)
    return out

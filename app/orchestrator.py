import json
from collections import Counter
from collections.abc import Awaitable, Callable

from agents.exceptions import AgentsException
from mcp.shared.exceptions import MCPError

from app import cards, planner
from app.editor import build_editor, editor_task
from app.llm import run_agent
from app.sessions import Session
from app.workers import build_workers
from core.money import with_rub

Emit = Callable[[dict], Awaitable[None]]


def found_sources(runs: list[dict]) -> list[str]:
    found = []
    for run in runs:
        for call in run["tools"]:
            result = call["result"]
            if call["tool"] == "search_kb" and isinstance(result, dict):
                found += [hit["source"] for hit in result.get("results", []) if hit.get("source")]
    return sorted(set(found))


def verify(plan: planner.Plan, runs: list[dict]) -> dict:
    promised = Counter(step.agent for step in plan.steps)
    done = Counter(run["agent"] for run in runs if run["ok"])
    missing = sorted((promised - done).elements())
    extra = sorted((done - promised).elements())
    return {"missing": missing, "extra": extra, "ok": not missing and not extra}


async def run_step(workers: dict, step: planner.Step) -> dict:
    try:
        run = await run_agent(workers[step.agent], step.task)
        return {"agent": step.agent, "task": step.task, "ok": True, **run}
    except AgentsException as e:
        return {
            "agent": step.agent,
            "task": step.task,
            "ok": False,
            "report": "агент не ответил",
            "tools": [],
            "error": type(e).__name__,
        }


DONE = {
    "plan_change": "Готово: сервер переведен на конфигурацию «{name}», плата {price} в месяц.",
    "service_toggle": "Готово: услуга {service} {state}.",
    "contacts_update": "Готово: контакты для уведомлений обновлены.",
}
REFUSALS = {
    "duplicate": "Эта операция уже исполнена, повтор не выполнялся.",
    "daily_limit": "Биллинг отклонил смену: дневной лимит, не больше трех смен в сутки. Могу позвать инженера.",
    "service_unavailable": "Не удалось выполнить: система хостинга не отвечает.",
}


def done_text(card: cards.Card, result: dict) -> str:
    if card.action == "plan_change":
        after = result["after"]
        return DONE["plan_change"].format(name=after["name"], price=after["price_rub"])
    if card.action == "service_toggle":
        state = "подключена" if card.details["enabled"] else "отключена"
        return DONE["service_toggle"].format(service=card.view["услуга"], state=state)
    return DONE[card.action]


async def execute_card(session: Session, card: cards.Card) -> str:
    if not cards.settle(card, "confirmed"):
        return "Карточка не найдена или истекла. Попросите заново, подготовлю новую."
    args = {
        "account": session.account_id,
        "action": card.action,
        "details_json": json.dumps(card.details, ensure_ascii=False),
        "idempotency_key": f"{card.action}:{card.pending_id}",
    }
    try:
        result = await session.pool.call("actions", "execute_action", args)
    except MCPError as e:
        result = {"outcome": e.message}
    outcome = result.get("outcome", "error")
    if outcome == "executed":
        return done_text(card, with_rub(result))
    return REFUSALS.get(outcome, f"Операция не состоялась: {outcome}.")


async def escalate(session: Session, card: cards.Card) -> str:
    note = f"пользователь попросил человека при карточке: {json.dumps(card.view, ensure_ascii=False)}"
    args = {"account": session.account_id, "subject": f"эскалация: {card.view['что']}", "note": note}
    ticket = await session.pool.call("actions", "create_ticket", args)
    return f"Передаю инженеру поддержки, обращение {ticket.get('ticket_id', '?')}. Карточку отменил."


async def answer_card(session: Session, card: cards.Card, message: str, emit: Emit) -> bool:
    answer = cards.classify_answer(message)
    if answer == "yes":
        text = await execute_card(session, card)
    elif answer == "no":
        cards.settle(card, "rejected")
        text = "Хорошо, отменяю. Ничего не изменено."
    elif answer == "operator":
        cards.settle(card, "rejected")
        text = await escalate(session, card)
    else:
        return False
    await emit({"type": "plan", "agents": [f"ответ на карточку: {answer}"], "dropped": []})
    await emit({"type": "reply", "text": text, "sources": []})
    return True


async def run_turn(session: Session, message: str, emit: Emit) -> None:
    card = cards.active(session)
    if card is not None and await answer_card(session, card, message, emit):
        return
    if session.planner is None:
        session.planner = planner.build_planner()
    raw_plan, session.thread = await planner.next_plan(session.planner, session.thread, message)
    plan, dropped = planner.gate(raw_plan)
    await emit(
        {
            "type": "plan",
            "agents": [f"{s.agent}: {s.task}" for s in plan.steps] or ["без агентов"],
            "dropped": dropped,
            "question": plan.question,
        }
    )

    if plan.question and not plan.steps:
        await emit({"type": "reply", "text": plan.question, "sources": []})
        return

    workers = build_workers(session, tuple(dict.fromkeys(s.agent for s in plan.steps)))
    runs, fresh = [], None
    for step in plan.steps:
        runs.append(await run_step(workers, step))
        fresh = cards.active(session)
        if fresh is not None and (card is None or fresh.pending_id != card.pending_id):
            break
    else:
        fresh = None
    done_part = planner.Plan(steps=plan.steps[: len(runs)], question=plan.question)
    await emit({"type": "verify", **verify(done_part, runs)})
    if fresh is not None:
        await emit({"type": "card", "pending_id": fresh.pending_id, "card": fresh.public()})

    found = found_sources(runs)
    reply = await run_agent(build_editor(session.login), editor_task(message, runs, found))
    cited = [source for source in found if source in reply["report"]]
    await emit({"type": "reply", "text": reply["report"], "sources": cited})

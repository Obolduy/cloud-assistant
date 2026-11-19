from collections import Counter
from collections.abc import Awaitable, Callable

from agents.exceptions import AgentsException

from app import planner
from app.editor import build_editor, editor_task
from app.llm import run_agent
from app.sessions import Session
from app.workers import build_workers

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


async def run_turn(session: Session, message: str, emit: Emit) -> None:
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
    runs = [await run_step(workers, step) for step in plan.steps]
    await emit({"type": "verify", **verify(plan, runs)})

    found = found_sources(runs)
    reply = await run_agent(build_editor(session.login), editor_task(message, runs, found))
    cited = [source for source in found if source in reply["report"]]
    await emit({"type": "reply", "text": reply["report"], "sources": cited})

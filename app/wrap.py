import json

from agents import FunctionTool
from agents.run_context import RunContextWrapper
from mcp.shared.exceptions import MCPError

from app import cards
from app.sessions import Session

SUBJECT_ARG = "account"


def _model_schema(schema: dict) -> dict:
    properties = {k: v for k, v in schema.get("properties", {}).items() if k != SUBJECT_ARG}
    required = [k for k in schema.get("required", []) if k != SUBJECT_ARG]
    return {**schema, "properties": properties, "required": required}


def _with_card(session: Session, name: str, result: dict) -> dict:
    if not name.startswith("prepare_") or not result.get("ok"):
        return result
    card = cards.create(session, result["action"], result["details"], result["view"])
    return {
        "card_created": True,
        "card": card.view,
        "next": "перескажи карточку пользователю и спроси «да» или «нет»; исполнить сам ты не можешь",
    }


def wrap_mcp_tool(session: Session, name: str) -> FunctionTool:
    resource = session.pool.resource_of(name)
    schema = session.pool.tool_schema(name)
    hides_subject = SUBJECT_ARG in schema.get("properties", {})

    async def invoke(ctx: RunContextWrapper, input_json: str) -> str:
        try:
            args = json.loads(input_json) if input_json and input_json.strip() else {}
        except ValueError:
            return json.dumps({"error": "bad_arguments", "detail": "аргументы не JSON, повтори вызов по схеме"})
        if hides_subject:
            args[SUBJECT_ARG] = session.account_id
        try:
            result = await session.pool.call(resource, name, args)
        except MCPError as e:
            data = e.data if isinstance(e.data, dict) else {}
            result = {"error": e.message, **data}
        except Exception as e:
            result = {"error": "tool_failed", "detail": str(e)[:160]}
        return json.dumps(_with_card(session, name, result), ensure_ascii=False)

    return FunctionTool(
        name=name,
        description=session.pool.tool_description(name),
        params_json_schema=_model_schema(schema) if hides_subject else schema,
        on_invoke_tool=invoke,
    )


def wrap_tools(session: Session, names: list[str]) -> list[FunctionTool]:
    known = set(session.pool.tool_names())
    return [wrap_mcp_tool(session, n) for n in names if n in known]

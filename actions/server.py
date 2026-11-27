from contextlib import asynccontextmanager

from mcp.server import MCPServer
from mcp.shared.exceptions import MCPError
from starlette.applications import Starlette
from starlette.routing import Mount

from actions import service
from actions.contracts import ActionError

ACTION_ERROR_CODE = -32002

actions = MCPServer(
    name="actions",
    instructions="Действия с аккаунтом. prepare_* ничего не исполняют и возвращают карточку для подтверждения.",
)


def _error(e: ActionError) -> MCPError:
    return MCPError(code=ACTION_ERROR_CODE, message=e.code, data=e.to_tool_result())


@actions.tool(
    description="Подготовить смену конфигурации сервера. Ничего не исполняет: возвращает карточку с ценой до "
    "и после, смена будет только после «да» пользователя. plan – название, как его назвал пользователь."
)
async def prepare_plan_change(account: str, plan: str) -> dict:
    try:
        return {"ok": True, **await service.prepare_plan_change(account, plan)}
    except ActionError as e:
        raise _error(e) from e


@actions.tool(
    description="Подготовить подключение (enabled=true) или отключение (enabled=false) услуги: бэкапы, "
    "дополнительный IPv4, защита от DDoS. Ничего не исполняет, возвращает карточку."
)
async def prepare_toggle_service(account: str, service_name: str, enabled: bool) -> dict:
    try:
        return {"ok": True, **await service.prepare_toggle_service(account, service_name, enabled)}
    except ActionError as e:
        raise _error(e) from e


@actions.tool(
    description="Подготовить смену почты и/или телефона для уведомлений об авариях. Передай только то, что "
    "меняется. Ничего не исполняет, возвращает карточку."
)
async def prepare_contacts_update(account: str, email: str | None = None, phone: str | None = None) -> dict:
    try:
        return {"ok": True, **await service.prepare_contacts_update(account, email, phone)}
    except ActionError as e:
        raise _error(e) from e


@actions.tool(description="Исполнить подтвержденное действие. Вызывает только код оркестратора после «да» по карточке.")
async def execute_action(account: str, action: str, details_json: str, idempotency_key: str) -> dict:
    try:
        return await service.execute_action(account, action, details_json, idempotency_key)
    except ActionError as e:
        raise _error(e) from e


@actions.tool(description="Создать обращение инженеру поддержки: subject – тема в несколько слов, note – суть.")
async def create_ticket(account: str, subject: str, note: str) -> dict:
    return await service.create_ticket(account, subject, note)


@asynccontextmanager
async def lifespan(app: Starlette):
    async with actions.session_manager.run():
        yield


def build_app() -> Starlette:
    return Starlette(routes=[Mount("/actions", app=actions.streamable_http_app())], lifespan=lifespan)

import json

import httpx

from actions.contracts import ActionError, normalize_email, normalize_phone, normalize_plan, normalize_service
from core import config
from core.money import format_rub

ACTIONS = ("plan_change", "service_toggle", "contacts_update")


async def _call(method: str, path: str, body: dict | None = None, params: dict | None = None) -> dict:
    try:
        async with httpx.AsyncClient(base_url=config.STAND_URL, trust_env=False, timeout=10) as client:
            r = await client.request(method, path, json=body, params=params)
    except httpx.TransportError as e:
        raise ActionError("service_unavailable", "система хостинга не отвечает") from e
    if r.status_code >= 500:
        raise ActionError("service_unavailable", "система хостинга не отвечает")
    if r.status_code == 404:
        raise ActionError("unknown_account", "аккаунт не найден")
    r.raise_for_status()
    return r.json()


async def _account(account: str) -> dict:
    return await _call("GET", "/mock/account", params={"account": account})


async def prepare_plan_change(account: str, plan_raw: str) -> dict:
    current = await _account(account)
    plans = (await _call("GET", "/mock/plans"))["plans"]
    target = normalize_plan(plan_raw, plans)
    server = current["server"]
    if target["code"] == server["plan_code"]:
        raise ActionError("same_plan", f"сервер уже на конфигурации «{target['name']}»", current=server["plan_name"])
    if target["disk_gb"] < server["disk_gb"]:
        raise ActionError(
            "disk_downgrade",
            f"диск не уменьшается: сейчас {server['disk_gb']} ГБ, у «{target['name']}» {target['disk_gb']} ГБ",
            disk_gb=server["disk_gb"],
        )
    return {
        "action": "plan_change",
        "details": {"plan": target["code"]},
        "view": {
            "что": "смена конфигурации",
            "сервер": server["hostname"],
            "с": f"{server['plan_name']} ({server['vcpu']} vCPU, {server['ram_gb']} ГБ, {server['disk_gb']} ГБ)",
            "на": f"{target['name']} ({target['vcpu']} vCPU, {target['ram_gb']} ГБ, {target['disk_gb']} ГБ)",
            "плата": f"{format_rub(server['price_kop'])}/мес → {format_rub(target['price_kop'])}/мес",
            "когда": "сразу, сервер перезагрузится, простой до 2 минут",
        },
    }


async def prepare_toggle_service(account: str, service_raw: str, enabled: bool) -> dict:
    current = await _account(account)
    service = normalize_service(service_raw, (await _call("GET", "/mock/services"))["services"])
    state = next((s["enabled"] for s in current["services"] if s["code"] == service["code"]), False)
    if enabled and state:
        raise ActionError("service_already_on", f"услуга «{service['name']}» уже подключена")
    if not enabled and not state:
        raise ActionError("service_already_off", f"услуга «{service['name']}» уже отключена")
    return {
        "action": "service_toggle",
        "details": {"service": service["code"], "enabled": enabled},
        "view": {
            "что": "подключение услуги" if enabled else "отключение услуги",
            "услуга": service["name"],
            "плата": f"{format_rub(service['price_kop'])}/мес" + ("" if enabled else ", перестанет списываться"),
        },
    }


async def prepare_contacts_update(account: str, email_raw: str | None, phone_raw: str | None) -> dict:
    current = await _account(account)
    email, phone = normalize_email(email_raw), normalize_phone(phone_raw)
    if email is None and phone is None:
        raise ActionError("nothing_to_update", "нет ни почты, ни телефона", example='email="ops@example.ru"')
    details, view = {}, {"что": "контакты для уведомлений об авариях"}
    if email and email != current["email"]:
        details["email"], view["почта"] = email, f"{current['email']} → {email}"
    if phone and phone != current["phone"]:
        details["phone"], view["телефон"] = phone, f"{current['phone']} → {phone}"
    if not details:
        raise ActionError("same_contacts", "новые контакты совпадают с текущими")
    return {"action": "contacts_update", "details": details, "view": view}


async def execute_action(account: str, action: str, details_json: str, idempotency_key: str) -> dict:
    try:
        details = json.loads(details_json or "{}")
    except ValueError as e:
        raise ActionError("bad_details", "details_json не JSON") from e
    if action == "plan_change":
        body = {"account": account, "plan": details.get("plan", ""), "idempotency_key": idempotency_key}
        return await _call("POST", "/mock/billing/plan-change", body)
    if action == "service_toggle":
        body = {"account": account, "service": details.get("service", ""), "enabled": bool(details.get("enabled"))}
        return await _call("POST", "/mock/account/services", body)
    if action == "contacts_update":
        body = {"account": account, "email": details.get("email"), "phone": details.get("phone")}
        return await _call("POST", "/mock/account/contacts", body)
    raise ActionError("unknown_action", f"действия «{action}» нет", available=list(ACTIONS))


async def create_ticket(account: str, subject: str, note: str) -> dict:
    return await _call("POST", "/mock/tickets", {"account": account, "subject": subject, "note": note})

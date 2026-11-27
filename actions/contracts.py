import re

BUSINESS_RULE_CODES = frozenset(
    {"same_plan", "disk_downgrade", "service_already_on", "service_already_off", "same_contacts"}
)

PLAN_ALIASES = {
    "start": ("старт", "start", "стартовый"),
    "standard": ("стандарт", "standard", "стандартный"),
    "pro": ("про", "pro", "профессиональный"),
    "gpu": ("gpu", "гпу", "видеокарта", "с видеокартой"),
}

SERVICE_ALIASES = {
    "backup": ("бэкапы", "бекапы", "бэкап", "бекап", "backup", "резервное копирование"),
    "ipv4": ("ipv4", "ip", "айпи", "дополнительный ipv4", "адрес", "второй адрес"),
    "ddos": ("ddos", "ддос", "защита от ddos", "защита от ддос", "защита"),
}


class ActionError(Exception):
    def __init__(self, code: str, message: str = "", **hints) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.hints = hints

    def to_tool_result(self) -> dict:
        return {"error": self.code, "detail": self.message, **self.hints}


def _clean(raw: str | None) -> str:
    return re.sub(r"\s+", " ", (raw or "").strip().strip("«»\"'").lower())


def normalize_plan(raw: str, plans: list[dict]) -> dict:
    wanted = _clean(raw)
    by_code = {p["code"]: p for p in plans}
    for code, aliases in PLAN_ALIASES.items():
        if wanted == code or wanted in aliases:
            return by_code[code]
    raise ActionError("unknown_plan", f"конфигурации «{raw}» нет", available=[p["name"] for p in plans])


def normalize_service(raw: str, services: list[dict]) -> dict:
    wanted = _clean(raw)
    by_code = {s["code"]: s for s in services}
    for code, aliases in SERVICE_ALIASES.items():
        if wanted == code or wanted in aliases:
            return by_code[code]
    raise ActionError("unknown_service", f"услуги «{raw}» нет", available=[s["name"] for s in services])


def normalize_phone(raw: str | None) -> str | None:
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] == "8":
        digits = "7" + digits[1:]
    if len(digits) != 11 or digits[0] != "7":
        raise ActionError("bad_phone", "телефон – 11 цифр, российский номер", example="+7 900 123-45-67")
    return f"+7 {digits[1:4]} {digits[4:7]}-{digits[7:9]}-{digits[9:]}"


def normalize_email(raw: str | None) -> str | None:
    if not raw:
        return None
    value = raw.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-zа-я]{2,}", value):
        raise ActionError("bad_email", "почта без @ или без домена", example="name@example.ru")
    return value

"""Janela do ensaio. Toda configuração parcial fecha o acesso ao canal."""

import hmac
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from django.conf import settings
from django.utils import timezone

from tenants import require_tenant

from .channels import Credentials


@dataclass(frozen=True)
class Window:
    phone: str = field(repr=False)
    start: int
    end: int

    def current(self) -> bool:
        return self.start <= timezone.now().timestamp() < self.end

    def contains(self, when: datetime) -> bool:
        return self.start <= when.timestamp() < self.end

    @property
    def interval(self) -> tuple[datetime, datetime]:
        return datetime.fromtimestamp(self.start, UTC), datetime.fromtimestamp(self.end, UTC)

    def scope(self, c: Credentials) -> str:
        fields = [
            "pilot-v1",
            c.project,
            c.connection_id,
            str(c.generation),
            c.token,
            self.phone,
            str(self.start),
            str(self.end),
        ]
        return hmac.digest(c.webhook_secret.encode(), "|".join(fields).encode(), "sha256").hex()


def window() -> Window | None:
    phone, start, end = settings.PILOT_PHONE, settings.PILOT_START, settings.PILOT_END
    if not (phone or start or end):
        return None
    if not (
        re.fullmatch(r"\+[1-9][0-9]{7,14}", phone)
        and re.fullmatch("[0-9]{10}", start)
        and re.fullmatch("[0-9]{10}", end)
        and 0 < int(end) - int(start) <= 86400
    ):
        raise ValueError("invalid_window")
    return Window(phone, int(start), int(end))


def permits(phone: str, when: datetime | None = None) -> bool:
    try:
        pilot = window()
    except ValueError:
        return False
    if not pilot:
        return True
    return (
        settings.AGENT_TENANTS == [require_tenant().slug]
        and pilot.phone == phone
        and pilot.current()
        and (when is None or pilot.contains(when))
    )


def receipt(c: Credentials, key: str, message: str) -> str:
    return hmac.digest(
        c.webhook_secret.encode(), f"receipt-v1|{key}|{message}".encode(), "sha256"
    ).hex()

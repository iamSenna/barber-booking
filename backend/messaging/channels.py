"""As chaves ficam fora do banco. Alterar credenciais exige uma nova geração."""

import hashlib
import json
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from .models import Channel


@dataclass(frozen=True)
class Credentials:
    tenant: str
    project: str
    connection_id: str
    generation: int
    token: str = field(repr=False)
    webhook_secret: str = field(repr=False)

    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps(vars(self), sort_keys=True).encode()).hexdigest()

    def matches(self, channel: Channel) -> bool:
        return (
            channel.revoked_at is None
            and channel.tenant.is_active
            and channel.tenant.slug == self.tenant
            and str(channel.connection_id) == self.connection_id
            and channel.generation == self.generation
            and channel.project == self.project
            and channel.fingerprint == self.fingerprint()
        )


def credentials() -> dict[str, Credentials]:
    try:
        raw = json.loads(settings.MESSAGING_CHANNELS_SECRET)
        if not isinstance(raw, list):
            raise ValueError
        url = urlsplit(settings.MESSAGING_URL)
        local = url.scheme == "http" and url.hostname == "127.0.0.1"
        if raw and (
            not url.hostname
            or url.username is not None
            or url.path
            or url.query
            or url.fragment
            or (not local and url.scheme != "https")
            or url.port == 0
        ):
            raise ValueError
        result = {}
        tenants: set[str] = set()
        secrets: set[str] = set()
        for item in raw:
            c = Credentials(**item)
            if (
                str(UUID(str(c.connection_id))) != c.connection_id
                or type(c.generation) is not int
                or not 0 < c.generation < 2**31
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", c.project)
                or not re.fullmatch(r"[a-z0-9-]{1,63}", c.tenant)
                or c.connection_id in result
                or c.tenant in tenants
            ):
                raise ValueError
            for secret in (c.token, c.webhook_secret):
                if not re.fullmatch(r"[A-Za-z0-9_=\-]{32,256}", secret) or secret in secrets:
                    raise ValueError
                secrets.add(secret)
            tenants.add(c.tenant)
            result[c.connection_id] = c
        return result
    except (TypeError, ValueError):
        raise ImproperlyConfigured("Configuração de mensagens inválida.") from None


def active(channel: Channel) -> Credentials | None:
    c = credentials().get(str(channel.connection_id))
    return c if c and c.matches(channel) else None

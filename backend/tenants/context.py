"""Tenant corrente num `ContextVar`, não só em `request` (ADR 0002, item 4).

O middleware grava aqui uma vez por requisição; tasks do Celery e comandos de gerenciamento
ativam o tenant com `tenant_context(tenant)`. Como é um `ContextVar`, o valor é por thread e
por task assíncrona, nunca global.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import Tenant


class TenantError(Exception):
    """Base dos erros de tenant."""


class TenantRequired(TenantError):
    """Uma operação que exige tenant ativo rodou sem nenhum."""

    def __init__(self, message: str = "nenhum tenant ativo neste contexto") -> None:
        super().__init__(message)


class TenantMismatch(TenantError):
    """Tentativa de gravar um registro em tenant diferente do corrente."""


_current_tenant: ContextVar[Tenant | None] = ContextVar("current_tenant", default=None)


def current_tenant() -> Tenant | None:
    """Tenant ativo, ou `None` em hosts da plataforma e fora de qualquer contexto."""
    return _current_tenant.get()


def require_tenant() -> Tenant:
    """Tenant ativo; levanta `TenantRequired` quando não há nenhum."""
    tenant = _current_tenant.get()
    if tenant is None:
        raise TenantRequired()
    return tenant


@contextmanager
def tenant_context(tenant: Tenant | None) -> Iterator[Tenant | None]:
    """Ativa `tenant` dentro do bloco e restaura o anterior ao sair, mesmo com exceção.

    `None` desativa o tenant corrente, para código da plataforma rodar sem filtro.
    """
    token = _current_tenant.set(tenant)
    try:
        yield tenant
    finally:
        _current_tenant.reset(token)

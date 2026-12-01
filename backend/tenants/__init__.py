"""Multi-tenant por linha, com o tenant resolvido pelo host (ADR 0002).

Uso corrente:

    from tenants import current_tenant, require_tenant, tenant_context

`current_tenant()` lê o tenant ativo de qualquer lugar (view, service, task, comando);
`tenant_context(tenant)` ativa um tenant fora do ciclo HTTP (Celery, comandos de gerenciamento).
Models de negócio herdam de `tenants.models.TenantModel`.
"""

from .context import (
    TenantError,
    TenantMismatch,
    TenantRequired,
    current_tenant,
    require_tenant,
    tenant_context,
)

__all__ = [
    "TenantError",
    "TenantMismatch",
    "TenantRequired",
    "current_tenant",
    "require_tenant",
    "tenant_context",
]

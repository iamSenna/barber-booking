"""Resolve o tenant pelo host, uma vez por requisição (ADR 0002, itens 2 e 3).

- `ryu.<dominio>` → `Tenant(slug="ryu")` ativo: vai para o `ContextVar` e para `request.tenant`.
- Apex (`<dominio>`), IP ou rótulo reservado (`www`, `api`, `admin`…): host da plataforma,
  `request.tenant = None`.
- Qualquer outro host: 404 antes de chegar a uma view; nunca um tenant padrão.
- `/api/v1/health` é a exceção: o orquestrador o chama direto no container, por qualquer host.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse

from .context import tenant_context
from .models import RESERVED_SLUGS, Tenant


class TenantRequest(HttpRequest):
    """`HttpRequest` depois do `TenantMiddleware`, para tipagem."""

    tenant: Tenant | None


def host_label(host: str) -> str | None:
    """Rótulo do tenant no host, ou `None` quando o host é da plataforma.

    `host` vem de `request.get_host()`, já validado contra `ALLOWED_HOSTS`.
    """
    hostname = host.rsplit(":", 1)[0].lower().rstrip(".")
    # IPv6 literal, ou host sem ponto (`localhost`, `testserver`, nome de container):
    # não tem subdomínio, logo é da plataforma.
    if hostname.startswith("[") or "." not in hostname:
        return None
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        return None

    base_domains: list[str] = settings.TENANT_BASE_DOMAINS
    for base in base_domains:
        base = base.lower().lstrip(".")
        if hostname == base:
            return None
        if hostname.endswith("." + base):
            label = hostname[: -len(base) - 1]
            # Só um nível de subdomínio é tenant; `a.b.<dominio>` não resolve.
            return None if "." in label or label in RESERVED_SLUGS else label
    # Host permitido mas fora dos domínios base (ex.: domínio próprio no futuro).
    label = hostname.split(".", 1)[0]
    return None if label in RESERVED_SLUGS else label


class TenantMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        exempt: list[str] = settings.TENANT_EXEMPT_PATHS
        if request.path in exempt:
            request.tenant = None  # type: ignore[attr-defined]
            return self.get_response(request)

        label = host_label(request.get_host())
        tenant: Tenant | None = None
        if label is not None:
            tenant = Tenant.objects.filter(slug=label, is_active=True).first()
            if tenant is None:
                return JsonResponse({"detail": "Barbearia não encontrada."}, status=404)

        request.tenant = tenant  # type: ignore[attr-defined]
        with tenant_context(tenant):
            return self.get_response(request)

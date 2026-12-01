"""Resolve o tenant pelo host, uma vez por requisição (ADR 0002, itens 2 e 3).

- `ryu.<base>` → `Tenant(slug="ryu")` ativo: vai para o `ContextVar` e para `request.tenant`.
- O próprio domínio base, IP, host sem ponto ou rótulo reservado (`www`, `api`, `admin`…):
  host da plataforma, `request.tenant = None`.
- Qualquer outro host (subdomínio sem tenant ativo, segundo nível, domínio fora de
  `TENANT_BASE_DOMAINS`): 404 antes de chegar a uma view; nunca um tenant padrão.
- `/api/v1/health` é a exceção: o orquestrador o chama direto no container, por qualquer host.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from enum import Enum

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse

from .context import tenant_context
from .models import RESERVED_SLUGS, Tenant


class HostKind(Enum):
    PLATFORM = "platform"
    TENANT = "tenant"
    UNKNOWN = "unknown"


class TenantRequest(HttpRequest):
    """`HttpRequest` depois do `TenantMiddleware`, para tipagem."""

    tenant: Tenant | None


def classify_host(host: str) -> tuple[HostKind, str | None]:
    """Diz se o host é da plataforma, de um tenant (e qual slug) ou desconhecido.

    `host` vem de `request.get_host()`, já validado contra `ALLOWED_HOSTS`. Só um nível de
    subdomínio de um domínio base é tenant; domínio próprio de barbearia fica para quando
    existir um mapeamento explícito (Cloudflare for SaaS), nunca por dedução do rótulo.
    """
    hostname = host.rsplit(":", 1)[0].lower().rstrip(".")
    # IPv6 literal, ou host sem ponto (`localhost`, `testserver`, nome de container):
    # não tem subdomínio, logo é da plataforma.
    if hostname.startswith("[") or "." not in hostname:
        return HostKind.PLATFORM, None
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        return HostKind.PLATFORM, None

    base_domains: list[str] = settings.TENANT_BASE_DOMAINS
    for base in base_domains:
        base = base.lower().lstrip(".")
        if hostname == base:
            return HostKind.PLATFORM, None
        if hostname.endswith("." + base):
            label = hostname[: -len(base) - 1]
            if "." in label:
                return HostKind.UNKNOWN, None
            if label in RESERVED_SLUGS:
                return HostKind.PLATFORM, None
            return HostKind.TENANT, label
    return HostKind.UNKNOWN, None


def host_label(host: str) -> str | None:
    """Slug do tenant no host, ou `None` para host da plataforma ou desconhecido."""
    kind, label = classify_host(host)
    return label if kind is HostKind.TENANT else None


TENANT_NOT_FOUND = {"detail": "Barbearia não encontrada.", "code": "tenant_not_found"}


def _not_found() -> HttpResponse:
    # `code` distingue este 404 do 404 de host da plataforma em `GET /api/v1/tenant`.
    return JsonResponse(TENANT_NOT_FOUND, status=404)


class TenantMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        exempt: list[str] = settings.TENANT_EXEMPT_PATHS
        if request.path in exempt:
            request.tenant = None  # type: ignore[attr-defined]
            return self.get_response(request)

        kind, label = classify_host(request.get_host())
        if kind is HostKind.UNKNOWN:
            return _not_found()

        tenant: Tenant | None = None
        if kind is HostKind.TENANT:
            tenant = Tenant.objects.filter(slug=label, is_active=True).first()
            if tenant is None:
                return _not_found()

        request.tenant = tenant  # type: ignore[attr-defined]
        with tenant_context(tenant):
            return self.get_response(request)

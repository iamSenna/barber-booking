"""Defesa em profundidade: sessão de um tenant não vale em outro host (ADR 0003, item 4).

O cookie de sessão não tem `Domain`, então o navegador já o prende ao host exato. Se mesmo
assim um cookie chegar ao host errado (cliente malicioso, ferramenta de teste), a sessão é
encerrada e a requisição segue como anônima. Conta de plataforma só vale em host da plataforma.
"""

from __future__ import annotations

from collections.abc import Callable

from django.contrib.auth import logout
from django.http import HttpRequest, HttpResponse

from tenants import current_tenant


class TenantSessionMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            tenant = current_tenant()
            expected = None if tenant is None else tenant.pk
            if user.tenant_id != expected:
                logout(request)
        return self.get_response(request)

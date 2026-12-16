"""Defesa em profundidade: sessão de um tenant não vale em outro host (ADR 0003, item 4).

O cookie de sessão não tem `Domain`, então o navegador já o prende ao host exato. Se mesmo
assim um cookie chegar ao host errado (cliente malicioso, ferramenta de teste), a sessão é
encerrada e a requisição segue como anônima. Conta de plataforma só vale em host da plataforma.
"""

from __future__ import annotations

from collections.abc import Callable

from django.conf import settings
from django.contrib.auth import SESSION_KEY, logout
from django.http import HttpRequest, HttpResponse

from tenants import current_tenant


class TenantSessionMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        exempt: list[str] = settings.TENANT_EXEMPT_PATHS
        if request.path in exempt:
            # Sem tenant resolvido (health): não há o que comparar, e não se mexe na sessão.
            return self.get_response(request)
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            tenant = current_tenant()
            expected = None if tenant is None else tenant.pk
            identity = request.session.get("verified_customer")
            if user.tenant_id != expected or (
                identity is not None
                and (user.role != "client" or user.customer_session_id != identity)
            ):
                logout(request)
        elif SESSION_KEY in request.session:
            # O backend pode retornar anônimo sem remover uma conta desativada.
            # A sessão não deve reaparecer quando a conta voltar a ficar ativa.
            logout(request)
        return self.get_response(request)

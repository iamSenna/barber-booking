"""Autenticação por telefone e senha dentro do tenant do host (ADR 0003, item 2)."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.backends import ModelBackend
from django.http import HttpRequest

from tenants import current_tenant

from .models import Role, User, make_login_key


class TenantPhoneBackend(ModelBackend):
    """Recebe `phone` e `password`; o tenant vem do contexto da requisição, nunca do cliente.

    Em host de tenant só a conta daquele tenant é aceita; em host da plataforma (admin) só a
    conta da plataforma. O formulário do admin manda `username`: é o telefone.

    Cliente de barbearia (`role=client` com `tenant`) não entra por senha, mesmo que alguém
    tenha definido uma pelo admin (ADR 0005, item 1): ele chega pelo token da reserva. A conta
    da plataforma (`tenant` nulo) entra qualquer que seja o `role`.
    """

    def authenticate(
        self,
        request: HttpRequest | None,
        username: str | None = None,
        password: str | None = None,
        *,
        phone: str | None = None,
        **kwargs: Any,
    ) -> User | None:
        phone = (phone or username or "").strip()
        if not phone or password is None:
            return None
        tenant = current_tenant()
        login_key = make_login_key(None if tenant is None else tenant.pk, phone)
        try:
            user = User.objects.get(login_key=login_key)
        except User.DoesNotExist:
            _mesmo_custo(password)  # conta inexistente: não revelar quem existe
            return None
        # A senha é conferida antes do papel: mesmo custo para cliente e para equipe. Conta sem
        # senha utilizável (o cliente da ADR 0005) falharia na hora e se revelaria pelo tempo.
        senha_ok = user.check_password(password) if user.has_usable_password() else False
        if not user.has_usable_password():
            _mesmo_custo(password)
        if user.tenant_id is not None and user.role == Role.CLIENT:
            return None
        if senha_ok and self.user_can_authenticate(user):
            return user
        return None


def _mesmo_custo(password: str) -> None:
    """Gasta o mesmo hash de uma conferência real, para a recusa demorar igual."""
    User().set_password(password)

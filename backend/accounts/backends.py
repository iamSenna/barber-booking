"""Autenticação por telefone e senha dentro do tenant do host (ADR 0003, item 2)."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.backends import ModelBackend
from django.http import HttpRequest

from tenants import current_tenant

from .models import User, make_login_key


class TenantPhoneBackend(ModelBackend):
    """Recebe `phone` e `password`; o tenant vem do contexto da requisição, nunca do cliente.

    Em host de tenant só a conta daquele tenant é aceita; em host da plataforma (admin) só a
    conta da plataforma. O formulário do admin manda `username`: é o telefone.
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
            # Mesmo custo de hash para conta inexistente, para não revelar quem existe.
            User().set_password(password)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None

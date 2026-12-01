"""Permissões por papel dentro da barbearia do host.

O `TenantSessionMiddleware` já encerrou qualquer sessão que não seja deste tenant, então
aqui basta olhar o papel; mesmo assim o tenant da conta é conferido, por segurança.
"""

from typing import Any

from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from tenants.context import current_tenant

from .models import Role


def has_role(user: Any, *roles: str) -> bool:
    """Conta logada, desta barbearia e com um dos papéis."""
    if not getattr(user, "is_authenticated", False):
        return False
    tenant = current_tenant()
    if tenant is None or getattr(user, "tenant_id", None) != tenant.pk:
        return False
    return getattr(user, "role", None) in roles


def is_owner(user: Any) -> bool:
    return has_role(user, Role.OWNER)


class IsOwner(BasePermission):
    message = "Só o dono da barbearia pode fazer isso."

    def has_permission(self, request: Request, view: APIView) -> bool:
        return is_owner(request.user)


class OwnerWritesAnyoneReads(BasePermission):
    """Leitura pública (fluxo do cliente, sem login); escrita só do dono."""

    message = IsOwner.message

    def has_permission(self, request: Request, view: APIView) -> bool:
        return request.method in SAFE_METHODS or is_owner(request.user)

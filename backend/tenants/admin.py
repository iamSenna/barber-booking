"""Admin da plataforma: o `Tenant` e a base para os models de negócio.

`TenantModelAdmin` enxerga todas as barbearias (`all_tenants`) e edita dentro do tenant do
registro. Criar registros de negócio é trabalho do dono pela API, por isso não há "adicionar";
e por padrão nada se apaga (reservas vão apontar para catálogo e agenda): o admin desativa,
como o dono. Um admin de configuração (não histórico) libera o "excluir" de propósito.
"""

from typing import Any

from django.contrib import admin
from django.contrib.admin.utils import unquote
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse

from .context import tenant_context
from .models import Tenant


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("slug", "name", "timezone", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("slug", "name")
    readonly_fields = ("created_at", "updated_at")


class TenantModelAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    actions = None  # sem "excluir selecionados"

    def get_queryset(self, request: HttpRequest) -> QuerySet[Any]:
        queryset: QuerySet[Any] = self.model.all_tenants.all()
        return queryset

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def changeform_view(
        self,
        request: HttpRequest,
        object_id: str | None = None,
        form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> HttpResponse:
        # O formulário inteiro (choices, validação do model, save, M2M e a renderização dos
        # campos) roda com o tenant do registro ativo: `clean()` e os managers padrão
        # exigem um. O TemplateResponse é renderizado aqui dentro pelo mesmo motivo.
        obj = self.get_object(request, unquote(object_id)) if object_id else None
        with tenant_context(obj.tenant if obj is not None else None):
            response = super().changeform_view(request, object_id, form_url, extra_context)
            if hasattr(response, "render"):
                response.render()
            return response

    def delete_view(
        self, request: HttpRequest, object_id: str, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        # `TenantModel.delete()` exige o tenant corrente (só vale nos admins que liberam).
        obj = self.get_object(request, unquote(object_id))
        with tenant_context(obj.tenant if obj is not None else None):
            response = super().delete_view(request, object_id, extra_context)
            if hasattr(response, "render"):
                response.render()
            return response

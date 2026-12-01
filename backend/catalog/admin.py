"""Admin da plataforma: enxerga todas as barbearias (`all_tenants`) e edita dentro do tenant
do registro. Criar catálogo é trabalho do dono pela API, por isso não há "adicionar" aqui; e
nada se apaga (reservas vão apontar para estes registros), por isso não há "excluir": o
admin desativa, como o dono."""

from typing import Any

from django.contrib import admin
from django.contrib.admin.utils import unquote
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse

from tenants import tenant_context

from .models import Professional, Service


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


@admin.register(Professional)
class ProfessionalAdmin(TenantModelAdmin):
    list_display = ("display_name", "tenant", "user", "is_active", "updated_at")
    list_filter = ("tenant", "is_active")
    search_fields = ("display_name", "tenant__slug", "user__phone")
    readonly_fields = ("tenant", "user", "created_at", "updated_at")


@admin.register(Service)
class ServiceAdmin(TenantModelAdmin):
    list_display = ("name", "tenant", "duration_minutes", "price", "is_active", "updated_at")
    list_filter = ("tenant", "is_active")
    search_fields = ("name", "tenant__slug")
    readonly_fields = ("tenant", "restricted_to", "created_at", "updated_at")

    @admin.display(description="restrito a")
    def restricted_to(self, obj: Service) -> str:
        # Quem define a restrição é o dono, pela API; aqui só se vê.
        nomes = [p.display_name for p in obj.professionals.all()]
        return ", ".join(nomes) if nomes else "qualquer profissional"

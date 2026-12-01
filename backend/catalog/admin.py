"""Admin da plataforma: enxerga todas as barbearias (`all_tenants`) e grava dentro do tenant
do registro. Criar catálogo é trabalho do dono pela API, por isso não há "adicionar" aqui."""

from typing import Any

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from tenants import tenant_context

from .models import Professional, Service


class TenantModelAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    def get_queryset(self, request: HttpRequest) -> QuerySet[Any]:
        queryset: QuerySet[Any] = self.model.all_tenants.all()
        return queryset

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def save_model(self, request: HttpRequest, obj: Any, form: Any, change: bool) -> None:
        with tenant_context(obj.tenant):
            super().save_model(request, obj, form, change)

    def delete_model(self, request: HttpRequest, obj: Any) -> None:
        with tenant_context(obj.tenant):
            super().delete_model(request, obj)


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
    readonly_fields = ("tenant", "created_at", "updated_at")

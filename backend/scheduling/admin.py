"""Admin da plataforma para a agenda: enxerga, edita e, por ser configuração (não histórico),
apaga. Criar é pela API do dono ou do profissional."""

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from tenants.admin import TenantModelAdmin

from .models import Availability, AvailabilityException


class AgendaAdmin(TenantModelAdmin):
    readonly_fields = ("tenant", "professional")

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return bool(request.user.is_superuser)


@admin.register(Availability)
class AvailabilityAdmin(AgendaAdmin):
    list_display = ("professional", "tenant", "weekday", "start", "end")
    list_filter = ("tenant", "weekday")
    search_fields = ("professional__display_name", "tenant__slug")


@admin.register(AvailabilityException)
class AvailabilityExceptionAdmin(AgendaAdmin):
    list_display = ("professional", "tenant", "date", "start", "end", "note")
    list_filter = ("tenant",)
    search_fields = ("professional__display_name", "tenant__slug", "note")

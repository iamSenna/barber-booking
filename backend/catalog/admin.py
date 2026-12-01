"""Admin da plataforma para o catálogo: enxerga e edita, não cria nem apaga (ver
`tenants.admin.TenantModelAdmin`)."""

from django.contrib import admin

from tenants.admin import TenantModelAdmin

from .models import Professional, Service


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

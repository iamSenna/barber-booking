from rest_framework import serializers

from .models import Tenant


class TenantSerializer(serializers.ModelSerializer[Tenant]):
    """O que a SPA precisa no boot: quem é a barbearia do host, os tokens do tema e até
    quantos dias à frente o cliente marca (`booking_horizon_days`, o seletor de dias)."""

    class Meta:
        model = Tenant
        fields = ["slug", "name", "timezone", "theme", "booking_horizon_days"]
        read_only_fields = fields

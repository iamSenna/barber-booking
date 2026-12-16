from rest_framework import serializers

from messaging.access import required

from .models import Tenant


class TenantSerializer(serializers.ModelSerializer[Tenant]):
    """O que a SPA precisa no boot: quem é a barbearia do host, os tokens do tema e até
    quantos dias à frente o cliente marca (`booking_horizon_days`, o seletor de dias)."""

    customer_verification = serializers.SerializerMethodField()

    def get_customer_verification(self, obj: Tenant) -> bool:
        return required()

    class Meta:
        model = Tenant
        fields = [
            "slug",
            "name",
            "timezone",
            "theme",
            "booking_horizon_days",
            "customer_verification",
        ]
        read_only_fields = fields

from rest_framework import serializers

from .models import Tenant


class TenantSerializer(serializers.ModelSerializer[Tenant]):
    """O que a SPA precisa no boot: quem é a barbearia do host e os tokens do tema."""

    class Meta:
        model = Tenant
        fields = ["slug", "name", "timezone", "theme"]
        read_only_fields = fields

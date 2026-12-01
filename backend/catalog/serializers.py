from django.db.models import QuerySet
from rest_framework import serializers

from accounts.models import User
from core.serializers import CleanOnSaveMixin
from tenants.context import require_tenant

from .models import Professional, Service, ServiceProfessional


class TenantUserField(serializers.PrimaryKeyRelatedField[User]):
    """Só contas da barbearia do host: id de outra barbearia é "não existe", não "é de outra"."""

    def get_queryset(self) -> QuerySet[User]:
        return User.objects.filter(tenant=require_tenant(), is_active=True)


class ProfessionalSerializer(CleanOnSaveMixin, serializers.ModelSerializer[Professional]):
    """Quem atende na barbearia do host."""

    user = TenantUserField(
        allow_null=True,
        required=False,
        help_text="Conta de login (papel profissional ou dono). Vazio: profissional sem login.",
    )

    class Meta:
        model = Professional
        fields = ["id", "user", "display_name", "is_active"]


class ServiceSerializer(CleanOnSaveMixin, serializers.ModelSerializer[Service]):
    """Um serviço do catálogo, com a restrição de quem o atende."""

    # O manager (não `.all()`) é avaliado a cada requisição, já dentro do tenant do host.
    professional_ids = serializers.PrimaryKeyRelatedField[Professional](
        many=True,
        source="professionals",
        queryset=Professional.objects,
        required=False,
        help_text="Restringe quem atende este serviço. Vazio: qualquer profissional ativo.",
    )
    is_restricted = serializers.SerializerMethodField(
        help_text="Há restrição de profissionais. Na leitura pública `professional_ids` traz só "
        "os ativos: restrito com a lista vazia significa que ninguém atende no momento."
    )

    class Meta:
        model = Service
        fields = [
            "id",
            "name",
            "duration_minutes",
            "price",
            "is_active",
            "professional_ids",
            "is_restricted",
        ]

    def get_is_restricted(self, service: Service) -> bool:
        restricted = getattr(service, "restricted", None)  # anotado pela view
        if restricted is None:
            restricted = ServiceProfessional.objects.filter(service=service).exists()
        return bool(restricted)

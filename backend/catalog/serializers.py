from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import QuerySet
from rest_framework import serializers

from accounts.models import User
from tenants.context import require_tenant

from .models import Professional, Service


class CleanOnSaveMixin:
    """Converte o `ValidationError` do `full_clean()` do model em 400 com os campos.

    As regras que só o model conhece (nome único na barbearia, conta de outro papel) viram
    resposta normal da API, em vez de 500.
    """

    def create(self, validated_data: dict[str, Any]) -> Any:
        try:
            return super().create(validated_data)  # type: ignore[misc]
        except DjangoValidationError as error:
            raise serializers.ValidationError(serializers.as_serializer_error(error)) from error

    def update(self, instance: Any, validated_data: dict[str, Any]) -> Any:
        try:
            return super().update(instance, validated_data)  # type: ignore[misc]
        except DjangoValidationError as error:
            raise serializers.ValidationError(serializers.as_serializer_error(error)) from error


class TenantUserField(serializers.PrimaryKeyRelatedField[User]):
    """Só contas da barbearia do host: id de outra barbearia é "não existe", não "é de outra"."""

    def get_queryset(self) -> QuerySet[User]:
        return User.objects.filter(tenant=require_tenant(), is_active=True)


class ProfessionalSerializer(CleanOnSaveMixin, serializers.ModelSerializer[Professional]):
    user = TenantUserField(
        allow_null=True,
        required=False,
        help_text="Conta de login (papel profissional ou dono). Vazio: profissional sem login.",
    )

    class Meta:
        model = Professional
        fields = ["id", "user", "display_name", "is_active"]


class ServiceSerializer(CleanOnSaveMixin, serializers.ModelSerializer[Service]):
    # O manager (não `.all()`) é avaliado a cada requisição, já dentro do tenant do host.
    professional_ids = serializers.PrimaryKeyRelatedField[Professional](
        many=True,
        source="professionals",
        queryset=Professional.objects,
        required=False,
        help_text="Restringe quem atende este serviço. Vazio: qualquer profissional ativo.",
    )

    class Meta:
        model = Service
        fields = ["id", "name", "duration_minutes", "price", "is_active", "professional_ids"]

from collections.abc import Callable
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from rest_framework import serializers

from accounts.models import User
from tenants.context import require_tenant

from .models import Professional, Service, ServiceProfessional


class CleanOnSaveMixin:
    """Grava numa transação e converte em 400 o que o banco e o model recusam.

    - `ValidationError` do `full_clean()` (nome único na barbearia, conta de outro papel)
      vira resposta normal da API, com os campos, em vez de 500.
    - Duas requisições disputando o mesmo nome passam ambas pela checagem do `clean()`; a
      que perde na constraint única recebe o mesmo 400 no campo, não 500.
    - Linha e vínculos (M2M) entram ou ficam de fora juntos.
    - No `update()`, a linha é relida com `SELECT … FOR UPDATE`: dois PATCHes simultâneos
      entram em fila e o segundo parte do que o primeiro gravou (campo a campo e na
      restrição), em vez de sobrescrever com valores velhos.
    """

    def _gravar(self, operacao: Callable[[], Any]) -> Any:
        model = self.Meta.model  # type: ignore[attr-defined]
        try:
            with transaction.atomic():
                return operacao()
        except DjangoValidationError as error:
            raise serializers.ValidationError(serializers.as_serializer_error(error)) from error
        except IntegrityError as error:
            if model.name_unique_constraint not in str(error):
                raise
            raise serializers.ValidationError(
                {model.name_field: [model.name_taken_message]}
            ) from error

    def create(self, validated_data: dict[str, Any]) -> Any:
        def operacao() -> Any:
            return super(CleanOnSaveMixin, self).create(validated_data)  # type: ignore[misc]

        return self._gravar(operacao)

    def update(self, instance: Any, validated_data: dict[str, Any]) -> Any:
        def operacao() -> Any:
            atual = type(instance).objects.select_for_update().get(pk=instance.pk)
            return super(CleanOnSaveMixin, self).update(atual, validated_data)  # type: ignore[misc]

        return self._gravar(operacao)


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

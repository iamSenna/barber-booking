from collections.abc import Callable
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import serializers


class DetailSerializer(serializers.Serializer[None]):
    """Corpo padrão das respostas só com mensagem (`{"detail": "..."}`).

    `code` entra quando a SPA precisa distinguir casos com o mesmo status (por exemplo, o
    404 de host da plataforma do 404 de barbearia inexistente).
    """

    detail = serializers.CharField()
    code = serializers.CharField(required=False)


class CleanOnSaveMixin:
    """Grava numa transação e converte em 400 o que o banco e o model recusam.

    Para `ModelSerializer` de um `ValidatedTenantModel` (o `save()` roda `full_clean()`):

    - `ValidationError` do model (nome único na barbearia, janela sobreposta) vira resposta
      normal da API, com os campos, em vez de 500.
    - Duas requisições disputando a mesma constraint passam ambas pelo `clean()`; a que
      perde no banco recebe o 400 que `Model.constraint_errors` mapeia, não 500.
    - Linha e vínculos (M2M) entram ou ficam de fora juntos.
    - No `update()`, a linha é relida com `SELECT … FOR UPDATE`: dois PATCHes simultâneos
      entram em fila e o segundo parte do que o primeiro gravou, em vez de sobrescrever
      com valores velhos. `lock_for_write()` deixa o serializer travar também as linhas de
      que a validação depende (por exemplo, o profissional dono de uma agenda).
    """

    def lock_for_write(self, instance: Any | None, validated_data: dict[str, Any]) -> None:
        """Chamado dentro da transação, antes de gravar. Por padrão não trava nada a mais."""

    def _gravar(self, operacao: Callable[[], Any]) -> Any:
        model = self.Meta.model  # type: ignore[attr-defined]
        try:
            with transaction.atomic():
                return operacao()
        except DjangoValidationError as error:
            raise serializers.ValidationError(serializers.as_serializer_error(error)) from error
        except IntegrityError as error:
            constraint_errors: dict[str, dict[str, str]] = getattr(model, "constraint_errors", {})
            for constraint, erros in constraint_errors.items():
                if constraint in str(error):
                    raise serializers.ValidationError(
                        {campo: [mensagem] for campo, mensagem in erros.items()}
                    ) from error
            raise

    def create(self, validated_data: dict[str, Any]) -> Any:
        def operacao() -> Any:
            self.lock_for_write(None, validated_data)
            return super(CleanOnSaveMixin, self).create(validated_data)  # type: ignore[misc]

        return self._gravar(operacao)

    def update(self, instance: Any, validated_data: dict[str, Any]) -> Any:
        def operacao() -> Any:
            atual = type(instance).objects.select_for_update().get(pk=instance.pk)
            self.lock_for_write(atual, validated_data)
            return super(CleanOnSaveMixin, self).update(atual, validated_data)  # type: ignore[misc]

        return self._gravar(operacao)

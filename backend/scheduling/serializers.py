from typing import Any

from rest_framework import serializers

from catalog.models import Professional
from core.serializers import CleanOnSaveMixin

from .models import Availability, AvailabilityException


class AgendaSerializer(CleanOnSaveMixin, serializers.ModelSerializer[Any]):
    """Base: `professional` da barbearia do host e escrita travada no profissional."""

    # O manager (não `.all()`) é avaliado a cada requisição, já dentro do tenant do host:
    # id de outra barbearia é "não existe".
    professional = serializers.PrimaryKeyRelatedField[Professional](
        queryset=Professional.objects, help_text="Profissional desta barbearia."
    )

    def lock_for_write(self, instance: Any | None, validated_data: dict[str, Any]) -> None:
        # A checagem de sobreposição do `clean()` lê as outras janelas do profissional;
        # travar a linha dele põe em fila duas escritas simultâneas na mesma agenda, senão
        # as duas passariam e gravariam janelas cruzadas.
        atual = getattr(instance, "professional", None)
        for professional in {validated_data.get("professional"), atual}:
            if professional is not None:
                Professional.objects.select_for_update().get(pk=professional.pk)


class AvailabilitySerializer(AgendaSerializer):
    """Uma janela da semana padrão (hora local da barbearia)."""

    class Meta:
        model = Availability
        fields = ["id", "professional", "weekday", "start", "end"]
        # Sem o UniqueTogetherValidator do DRF: ele responderia em `non_field_errors` e
        # tornaria os campos obrigatórios no PATCH. O `clean()` do model (sobreposição) e
        # `constraint_errors` cobrem o mesmo caso, respondendo no campo `start`.
        validators: list[Any] = []


class AvailabilityExceptionSerializer(AgendaSerializer):
    """Uma data fora do padrão: `start` e `end` nulos fecham o dia; preenchidos, substituem a
    semana padrão nessa data."""

    start = serializers.TimeField(
        required=False, allow_null=True, help_text="Vazio (com `end` vazio): dia fechado."
    )
    end = serializers.TimeField(required=False, allow_null=True)

    class Meta:
        model = AvailabilityException
        fields = ["id", "professional", "date", "start", "end", "note"]
        validators: list[Any] = []  # idem; e `start` nulo precisa continuar permitido


class SlotSerializer(serializers.Serializer[Any]):
    """Um horário livre, no fuso da barbearia (com offset)."""

    start = serializers.DateTimeField(help_text="Início, no fuso da barbearia.")
    end = serializers.DateTimeField(help_text="Fim, no fuso da barbearia.")
    professional = serializers.IntegerField(help_text="Profissional que atende nesse horário.")


class SlotsSerializer(serializers.Serializer[Any]):
    """Resposta de `GET /slots` (#15): só leitura, montada pela view."""

    day = serializers.DateField()
    timezone = serializers.CharField()
    step_minutes = serializers.IntegerField()
    slots = SlotSerializer(many=True)

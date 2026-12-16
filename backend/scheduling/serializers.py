from datetime import datetime
from typing import Any

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from accounts.models import validate_e164
from catalog.models import Professional, Service
from core.serializers import CleanOnSaveMixin

from .models import Availability, AvailabilityException, Booking, BookingSource, BookingStatus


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


class SlotDaysSerializer(serializers.Serializer[Any]):
    """Resposta de `GET /slots/days` (#40): só leitura, montada pela view."""

    timezone = serializers.CharField()
    horizon_days = serializers.IntegerField(
        help_text="Dias à frente, incluindo o último dia e hoje."
    )
    days = serializers.ListField(child=serializers.DateField())


# --- reserva (#16) ---------------------------------------------------------------------------


class InicioComFusoField(serializers.DateTimeField):
    """`start` de um pedido de reserva: ISO 8601 **com** fuso. O DRF leria um valor sem fuso
    no fuso do servidor; aqui cada barbearia tem o seu, então sem fuso é erro do pedido."""

    default_error_messages = {"naive": "Informe o horário com fuso (ex.: 2026-12-07T09:00-03:00)."}

    def enforce_timezone(self, value: datetime) -> datetime:
        if timezone.is_naive(value):
            self.fail("naive")
        return value


class BookingCreateSerializer(serializers.Serializer[Any]):
    """Pedido de reserva (`POST /bookings`): o que o cliente escolheu e quem ele é.

    `professional` e `service` são ids desta barbearia (id de outra é "não existe"); quem
    confere se o profissional atende o serviço e se o horário está livre é o service.
    """

    professional = serializers.PrimaryKeyRelatedField[Professional](
        queryset=Professional.objects, help_text="Profissional desta barbearia."
    )
    service = serializers.PrimaryKeyRelatedField[Service](
        queryset=Service.objects, help_text="Serviço desta barbearia."
    )
    start = InicioComFusoField(help_text="Início, um `start` de `GET /slots` (ISO 8601 com fuso).")
    phone = serializers.CharField(
        max_length=16,
        validators=[validate_e164],
        help_text="Telefone do cliente em E.164 (+5511999999999); é a identidade dele aqui.",
    )
    name = serializers.CharField(
        max_length=120,
        required=False,
        allow_blank=True,
        default="",
        help_text="Nome do cliente; só entra se ele ainda não tem conta nesta barbearia.",
    )


class BookingRescheduleSerializer(serializers.Serializer[Any]):
    """Novo início para remarcar (`POST .../reschedule`)."""

    start = InicioComFusoField(
        help_text="Novo início, um `start` de `GET /slots` (ISO 8601 com fuso)."
    )


class RecusaSerializer(serializers.Serializer[None]):
    """Corpo das recusas da agenda (409) e do token (404): `detail` e um `code` estável
    (`horario_indisponivel`, `prazo_vencido`, `token_invalido`...), para a SPA decidir sem
    olhar a mensagem."""

    detail = serializers.CharField()
    code = serializers.CharField()


class BookingCustomerSerializer(serializers.Serializer[Any]):
    phone = serializers.CharField()
    name = serializers.CharField()


class HorarioDaReservaSerializer(serializers.Serializer[Booking]):
    """`id` e o horário da reserva no fuso da barbearia: a parte que qualquer resposta mostra."""

    id = serializers.IntegerField()
    start = serializers.SerializerMethodField()
    end = serializers.SerializerMethodField()
    timezone = serializers.CharField(source="tenant.timezone")

    @extend_schema_field(OpenApiTypes.DATETIME)
    def get_start(self, reserva: Booking) -> str:
        inicio: datetime = reserva.slot.lower
        return inicio.astimezone(reserva.tenant.tzinfo).isoformat()

    @extend_schema_field(OpenApiTypes.DATETIME)
    def get_end(self, reserva: Booking) -> str:
        fim: datetime = reserva.slot.upper
        return fim.astimezone(reserva.tenant.tzinfo).isoformat()


class PublicBookingSerializer(HorarioDaReservaSerializer):
    """Dados da reserva, sem perfil do titular do telefone."""

    professional = serializers.IntegerField(source="professional_id")
    service = serializers.IntegerField(source="service_id")
    status = serializers.ChoiceField(choices=BookingStatus.choices)
    source = serializers.ChoiceField(choices=BookingSource.choices)  # type: ignore[assignment]
    rescheduled_to = serializers.IntegerField(
        source="rescheduled_to_id",
        allow_null=True,
        help_text="Id da reserva que substituiu esta ao remarcar; nulo se não foi remarcada.",
    )


class BookingSerializer(PublicBookingSerializer):
    """Apenas para a equipe autorizada a consultar esta agenda."""

    customer = BookingCustomerSerializer()


class PublicBookingWithTokenSerializer(PublicBookingSerializer):
    """Resposta da criação pública e da remarcação pelo link."""

    token = serializers.SerializerMethodField()

    @extend_schema_field(OpenApiTypes.STR)
    def get_token(self, reserva: Booking) -> str:
        token: str = self.context["token"]
        return token


class BookingWithTokenSerializer(PublicBookingWithTokenSerializer):
    """Detalhe e remarcação por sessão da equipe."""

    customer = BookingCustomerSerializer()


class BookingRepetidaSerializer(HorarioDaReservaSerializer):
    """200 de `POST /bookings` quando o pedido repete uma reserva ainda ativa: só `id`, o
    horário e `token` nulo (decisão de 05/12).

    Sem `customer` nem token novo: repetir telefone, profissional, serviço e horário não prova
    que quem pede é o cliente, então a resposta não devolve o nome gravado nem outro link; o
    link já foi entregue na primeira resposta (o reenvio fica para o WhatsApp da v0.3).
    """

    token = serializers.SerializerMethodField()

    @extend_schema_field({"type": "string", "nullable": True})
    def get_token(self, reserva: Booking) -> None:
        return None

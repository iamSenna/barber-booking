"""Disponibilidade por profissional (issue #13): semana padrão e exceções por data.

Os horários são hora local da barbearia (`Tenant.timezone`), sem fuso no banco: "abre às
9h" vale no relógio da parede, mesmo quando o fuso tem horário de verão. Quem converte
para UTC é o selector `janelas_do_dia`, no dia pedido. Reserva (#14) e horários livres
(#15) partem dali.

Regras que valem no `save()`, nas escritas em lote e na API (`ValidatedTenantModel`):
início antes do fim, horários em múltiplos de 5 minutos, janelas do mesmo profissional sem
sobreposição no mesmo dia e, nas exceções, "fechado" sozinho na data. O banco repete o que
consegue (início < fim, um início por dia, FK composta por tenant na migration 0002).

Reserva (issue #14): `Booking` guarda o horário como `tstzrange` em UTC e a constraint de
exclusão `scheduling_booking_no_overlap` (migration 0003, `btree_gist`) garante no banco que
duas reservas ativas do mesmo profissional nunca se cruzam, mesmo em transações simultâneas.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from datetime import UTC, datetime, time
from typing import Any, ClassVar, cast

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.core.exceptions import ValidationError
from django.db import models

# Sem stubs no django-stubs; os testes importam o tipo daqui.
from django.db.backends.postgresql.psycopg_any import (  # type: ignore[import-untyped]
    DateTimeTZRange as DateTimeTZRange,
)
from django.db.models import Q
from django.utils import timezone

from catalog.models import Professional, Service
from tenants.context import require_tenant
from tenants.models import (
    TenantModel,
    ValidatedTenantModel,
    ValidatingTenantManager,
    ValidatingTenantQuerySet,
)

from .exceptions import NO_OVERLAP_CONSTRAINT, traduzindo_conflito

# Passo da agenda: durações do catálogo e janelas de atendimento andam de 5 em 5 minutos.
STEP_MINUTES = 5

OVERLAP_MESSAGE = "Esta janela cruza outra do mesmo dia."


class Weekday(models.IntegerChoices):
    """Mesma numeração de `date.weekday()`: segunda é 0, domingo é 6."""

    MONDAY = 0, "segunda"
    TUESDAY = 1, "terça"
    WEDNESDAY = 2, "quarta"
    THURSDAY = 3, "quinta"
    FRIDAY = 4, "sexta"
    SATURDAY = 5, "sábado"
    SUNDAY = 6, "domingo"


def validate_step(value: time) -> None:
    if value.second or value.microsecond or value.minute % STEP_MINUTES:
        raise ValidationError(
            "Use horários em múltiplos de %(step)s minutos.",
            code="step",
            params={"step": STEP_MINUTES},
        )


def validate_window(start: time | None, end: time | None) -> tuple[time, time]:
    """Uma janela tem início e fim, e o fim vem depois do início (não vira a noite)."""
    if start is None or end is None:
        raise ValidationError(
            {"end": "Informe início e fim da janela (ou nenhum dos dois, para fechar o dia)."}
        )
    if end <= start:
        raise ValidationError({"end": "O fim precisa ser depois do início."})
    return start, end


def overlapping(queryset: models.QuerySet[Any], start: time, end: time) -> models.QuerySet[Any]:
    """Janelas do queryset que cruzam `[start, end)`; encostar (12:00 → 12:00) não cruza."""
    return queryset.filter(start__lt=end, end__gt=start)


class Availability(ValidatedTenantModel):
    """Semana padrão: uma janela `[start, end)` por linha, então o almoço são duas linhas no
    mesmo dia. Sem linha num dia da semana, o profissional não atende nesse dia."""

    constraint_errors = {
        "scheduling_availability_start_uniq": {
            "start": "Já existe uma janela começando neste horário neste dia."
        }
    }

    professional = models.ForeignKey(
        Professional,
        on_delete=models.CASCADE,
        related_name="availabilities",
        verbose_name="profissional",
    )
    weekday = models.PositiveSmallIntegerField("dia da semana", choices=Weekday.choices)
    start = models.TimeField("início", validators=[validate_step])
    end = models.TimeField("fim", validators=[validate_step])

    class Meta:
        verbose_name = "disponibilidade"
        verbose_name_plural = "disponibilidades"
        ordering = ["professional_id", "weekday", "start", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(start__lt=models.F("end")), name="scheduling_availability_start_lt_end"
            ),
            models.CheckConstraint(
                condition=Q(weekday__gte=0, weekday__lte=6),
                name="scheduling_availability_weekday_range",
            ),
            models.UniqueConstraint(
                fields=["professional", "weekday", "start"],
                name="scheduling_availability_start_uniq",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.professional_id} {self.get_weekday_display()} {self.start}–{self.end}"

    def siblings(self) -> models.QuerySet[Availability]:
        """Janelas do mesmo profissional no mesmo dia da semana, fora esta."""
        return Availability.objects.filter(
            professional_id=self.professional_id, weekday=self.weekday
        ).exclude(pk=self.pk)

    def clean(self) -> None:
        super().clean()
        start, end = validate_window(self.start, self.end)
        if overlapping(self.siblings(), start, end).exists():
            raise ValidationError({"start": OVERLAP_MESSAGE})


class AvailabilityException(ValidatedTenantModel):
    """Uma data fora do padrão: fechado (sem `start`/`end`) ou janela alternativa.

    Na data, as exceções substituem a semana padrão por inteiro: uma linha fechada e o dia
    não tem atendimento; uma ou mais janelas e só elas valem (um feriado de meio expediente
    com almoço são duas linhas). Fechado não convive com janela na mesma data.
    """

    constraint_errors = {
        "scheduling_exception_start_uniq": {
            "start": "Já existe uma exceção igual nesta data para este profissional."
        }
    }

    professional = models.ForeignKey(
        Professional,
        on_delete=models.CASCADE,
        related_name="availability_exceptions",
        verbose_name="profissional",
    )
    date = models.DateField("data")
    start = models.TimeField("início", null=True, blank=True, validators=[validate_step])
    end = models.TimeField("fim", null=True, blank=True, validators=[validate_step])
    note = models.CharField("motivo", max_length=120, blank=True)

    class Meta:
        verbose_name = "exceção de disponibilidade"
        verbose_name_plural = "exceções de disponibilidade"
        ordering = ["professional_id", "date", "start", "id"]
        constraints = [
            # Ou fechado (os dois nulos) ou uma janela válida.
            models.CheckConstraint(
                condition=Q(start__isnull=True, end__isnull=True)
                | Q(start__isnull=False, end__isnull=False, start__lt=models.F("end")),
                name="scheduling_exception_window",
            ),
            # Um "fechado" por data (NULL conta como igual) e um início por data.
            models.UniqueConstraint(
                fields=["professional", "date", "start"],
                name="scheduling_exception_start_uniq",
                nulls_distinct=False,
            ),
        ]

    def __str__(self) -> str:
        janela = "fechado" if self.is_closed else f"{self.start}–{self.end}"
        return f"{self.professional_id} {self.date} {janela}"

    @property
    def is_closed(self) -> bool:
        return self.start is None and self.end is None

    def siblings(self) -> models.QuerySet[AvailabilityException]:
        """Exceções do mesmo profissional na mesma data, fora esta."""
        return AvailabilityException.objects.filter(
            professional_id=self.professional_id, date=self.date
        ).exclude(pk=self.pk)

    def clean(self) -> None:
        super().clean()
        irmas = self.siblings()
        if self.is_closed:
            if irmas.exists():
                raise ValidationError(
                    {"date": "Esta data já tem janela especial; apague-a antes de fechar o dia."}
                )
            return
        start, end = validate_window(self.start, self.end)
        if irmas.filter(start__isnull=True).exists():
            raise ValidationError({"date": "Esta data está fechada; reabra-a antes."})
        if overlapping(irmas, start, end).exists():
            raise ValidationError({"start": OVERLAP_MESSAGE})


def windows_of(objs: Iterable[Availability | AvailabilityException]) -> list[tuple[time, time]]:
    """Pares (início, fim) das janelas, ignorando "fechado"."""
    return [(o.start, o.end) for o in objs if o.start is not None and o.end is not None]


# --- reserva ---------------------------------------------------------------------------------


class BookingStatus(models.TextChoices):
    CONFIRMED = "confirmed", "confirmada"
    PENDING_PAYMENT = "pending_payment", "aguardando sinal"
    CANCELLED = "cancelled", "cancelada"
    DONE = "done", "atendida"
    NO_SHOW = "no_show", "não compareceu"


class BookingSource(models.TextChoices):
    LINK = "link", "link"
    WHATSAPP = "whatsapp", "WhatsApp"
    PANEL = "painel", "painel"


# `tstzrange` aceita `infinity` como borda "finita" (`upper_inf` é só para borda ausente): fora
# desta faixa, que é a que o Python representa, o banco recusa (constraint `slot_finite`).
SLOT_MIN = datetime(1, 1, 1, tzinfo=UTC)
SLOT_MAX = datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)

# Só estas ocupam o horário: cancelada, atendida e falta saem da constraint de exclusão
# (atendida e falta já ficaram no passado; cancelada libera o horário na hora).
ACTIVE_STATUSES = (BookingStatus.CONFIRMED, BookingStatus.PENDING_PAYMENT)


def validate_slot(value: Any) -> DateTimeTZRange:
    """Um intervalo `[inicio, fim)` fechado dos dois lados, com datas cientes do fuso."""
    if isinstance(value, tuple | list):
        value = DateTimeTZRange(*value) if len(value) == 2 else None
    if not isinstance(value, DateTimeTZRange) or value.isempty:
        raise ValidationError({"slot": "Informe início e fim da reserva."})
    if value.lower is None or value.upper is None:
        raise ValidationError({"slot": "Informe início e fim da reserva."})
    if timezone.is_naive(value.lower) or timezone.is_naive(value.upper):
        raise ValidationError({"slot": "Início e fim precisam ter fuso horário."})
    if value.upper <= value.lower:
        raise ValidationError({"slot": "O fim precisa ser depois do início."})
    # Normaliza em UTC e para `[)`: `[9h, 10h)` e `[10h, 11h)` encostam sem se cruzar.
    return DateTimeTZRange(value.lower.astimezone(UTC), value.upper.astimezone(UTC), "[)")


def validate_customer(customer_id: Any, tenant_id: Any) -> None:
    """O cliente é desta barbearia. `User` não é `TenantModel`, então o TenantModel não confere.

    Um id que não existe fica para a validação da FK (erro no campo), não para cá.
    """
    if customer_id is None:
        return
    user_model = cast(type[models.Model], Booking._meta.get_field("customer").related_model)
    dono = (
        user_model._base_manager.filter(pk=customer_id).values_list("tenant_id", flat=True).first()
    )
    if dono is not None and dono != tenant_id:
        raise ValidationError({"customer": "O cliente não é desta barbearia."})


class BookingQuerySet(ValidatingTenantQuerySet):
    """Escritas em lote e `update()` também respondem `HorarioIndisponivel`."""

    def bulk_create(self, objs: Iterable[Any], *args: Any, **kwargs: Any) -> list[Any]:
        with traduzindo_conflito():
            return super().bulk_create(objs, *args, **kwargs)

    def bulk_update(
        self, objs: Iterable[Any], fields: Iterable[str], *args: Any, **kwargs: Any
    ) -> int:
        with traduzindo_conflito():
            return super().bulk_update(objs, fields, *args, **kwargs)

    def update(self, **kwargs: Any) -> int:
        with traduzindo_conflito():
            return super().update(**kwargs)


class BookingManager(ValidatingTenantManager):
    queryset_class = BookingQuerySet


class Booking(ValidatedTenantModel):
    """Uma reserva: profissional, cliente, serviço e o horário `slot` (`tstzrange`, UTC).

    O coração do produto é a constraint de exclusão `scheduling_booking_no_overlap`: para
    reservas ativas (`ACTIVE_STATUSES`) do mesmo profissional, dois `slot` não se cruzam.
    Quem perde a disputa recebe `HorarioIndisponivel`, inclusive quando as duas transações
    correm ao mesmo tempo (a segunda espera a primeira e só então o banco decide).

    Aqui só o que o banco garante. Se o horário cabe na agenda (`janelas_do_dia`), se o
    serviço é atendido pelo profissional e quem pode cancelar ou remarcar são regras dos
    services (#16); o status muda por eles, não por `PATCH` direto.
    """

    professional = models.ForeignKey(
        Professional, on_delete=models.PROTECT, related_name="bookings", verbose_name="profissional"
    )
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="bookings",
        verbose_name="cliente",
    )
    service = models.ForeignKey(
        Service, on_delete=models.PROTECT, related_name="bookings", verbose_name="serviço"
    )
    service_label = models.CharField(max_length=200, blank=True)
    professional_label = models.CharField(max_length=200, blank=True)
    slot = DateTimeRangeField("horário")  # tstzrange; `[)` é o padrão do campo
    status = models.CharField(
        "situação", max_length=16, choices=BookingStatus.choices, default=BookingStatus.CONFIRMED
    )
    source = models.CharField("origem", max_length=8, choices=BookingSource.choices)
    # Remarcar é cancelar e criar (#16); esta ligação diz para onde a cancelada foi, e o link
    # antigo do cliente segue a cadeia até a reserva vigente (decisão de 07/12, `tokens`).
    rescheduled_to = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="rescheduled_from",
        verbose_name="remarcada para",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects: ClassVar[BookingManager] = BookingManager()

    class Meta:
        verbose_name = "reserva"
        verbose_name_plural = "reservas"
        ordering = ["slot", "id"]
        constraints = [
            ExclusionConstraint(
                name=NO_OVERLAP_CONSTRAINT,
                expressions=[
                    ("professional", RangeOperators.EQUAL),
                    ("slot", RangeOperators.OVERLAPS),
                ],
                condition=Q(status__in=ACTIVE_STATUSES),
            ),
            # O banco repete o `validate_slot`: intervalo não vazio, finito e `[)`.
            models.CheckConstraint(
                condition=Q(
                    slot__isempty=False,
                    slot__lower_inf=False,
                    slot__upper_inf=False,
                    slot__lower_inc=True,
                    slot__upper_inc=False,
                ),
                name="scheduling_booking_slot_bounds",
            ),
            models.CheckConstraint(
                condition=Q(slot__startswith__gte=SLOT_MIN, slot__endswith__lte=SLOT_MAX),
                name="scheduling_booking_slot_finite",
            ),
            models.CheckConstraint(
                condition=Q(status__in=BookingStatus.values), name="scheduling_booking_status_known"
            ),
            models.CheckConstraint(
                condition=Q(source__in=BookingSource.values), name="scheduling_booking_source_known"
            ),
            # Só uma reserva cancelada aponta para outra, e nunca para si mesma.
            models.CheckConstraint(
                condition=Q(rescheduled_to__isnull=True)
                | (Q(status=BookingStatus.CANCELLED) & ~Q(rescheduled_to=models.F("id"))),
                name="scheduling_booking_rescheduled_only_cancelled",
            ),
            # Alvos das FKs compostas `(rescheduled_to_id, tenant_id)` e `(rescheduled_to_id,
            # customer_id)` (migration 0005): a cadeia que o token segue nunca muda de
            # barbearia nem de cliente, nem por SQL direto.
            models.UniqueConstraint(fields=["id", "tenant"], name="scheduling_booking_id_tenant"),
            models.UniqueConstraint(
                fields=["id", "customer"], name="scheduling_booking_id_customer"
            ),
        ]

    def __str__(self) -> str:
        inicio = self.slot.lower.astimezone(UTC) if self.slot and self.slot.lower else None
        quando = f"{inicio:%Y-%m-%d %H:%M}Z" if inicio else "?"
        return f"{self.professional_id} {quando} {self.status}"

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    def clean(self) -> None:
        super().clean()
        self.slot = validate_slot(self.slot)
        validate_customer(self.customer_id, self.tenant_id or require_tenant().pk)

    @classmethod
    def validate_update(cls, kwargs: dict[str, Any]) -> None:
        """`Booking.objects.update(customer=..., slot=...)` obedece às regras do `save()`."""
        if "slot" in kwargs:
            kwargs["slot"] = validate_slot(kwargs["slot"])
        customer = kwargs.get("customer", kwargs.get("customer_id"))
        if customer is not None:
            validate_customer(getattr(customer, "pk", customer), require_tenant().pk)

    def validate_constraints(self, exclude: Collection[str] | None = None) -> None:
        """Como o do Django, menos a constraint de exclusão: essa fica para o banco.

        Em Python ela seria só uma leitura sem lock (duas transações passariam juntas e
        uma cairia no banco mesmo assim), e a resposta tem que ser uma só, `HorarioIndisponivel`,
        venha do `clean()` ou da disputa entre transações.
        """
        errors: dict[str, list[ValidationError]] = {}
        for model_class, constraints in self.get_constraints():
            constraint: Any  # o stub do BaseConstraint não declara validate()
            for constraint in constraints:
                if constraint.name == NO_OVERLAP_CONSTRAINT:
                    continue
                try:
                    constraint.validate(model_class, self, exclude=exclude)
                except ValidationError as error:
                    errors = error.update_error_dict(errors)
        if errors:
            raise ValidationError(errors)

    def save(self, *args: Any, **kwargs: Any) -> None:
        with traduzindo_conflito():
            super().save(*args, **kwargs)


class BookingOperation(TenantModel):
    """Uma intenção concluída. Só guarda a assinatura do pedido e a reserva resultante."""

    key = models.UUIDField()
    fingerprint = models.CharField(max_length=64)
    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "key"], name="booking_operation_tenant_key")
        ]

    def __str__(self) -> str:
        return f"Operação {self.pk} da reserva {self.booking_id}"

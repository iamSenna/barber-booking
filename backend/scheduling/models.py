"""Disponibilidade por profissional (issue #13): semana padrão e exceções por data.

Os horários são hora local da barbearia (`Tenant.timezone`), sem fuso no banco: "abre às
9h" vale no relógio da parede, mesmo quando o fuso tem horário de verão. Quem converte
para UTC é o selector `janelas_do_dia`, no dia pedido. Reserva (#14) e horários livres
(#15) partem dali.

Regras que valem no `save()`, nas escritas em lote e na API (`ValidatedTenantModel`):
início antes do fim, horários em múltiplos de 5 minutos, janelas do mesmo profissional sem
sobreposição no mesmo dia e, nas exceções, "fechado" sozinho na data. O banco repete o que
consegue (início < fim, um início por dia, FK composta por tenant na migration 0002).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import time
from typing import Any

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from catalog.models import Professional
from tenants.models import ValidatedTenantModel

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

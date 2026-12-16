"""Leitura da agenda: o que a semana padrão e as exceções dizem de um dia, em UTC, e os
horários em que um serviço cabe (#15).

Roda dentro do tenant do profissional (a view já está nele; task e comando usam
`tenant_context`). Reserva (#16) parte de `horarios_livres`.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any, NamedTuple

from django.utils import timezone

from catalog.models import Professional, Service

from .models import (
    ACTIVE_STATUSES,
    Availability,
    AvailabilityException,
    Booking,
    DateTimeTZRange,
    windows_of,
)

PASSO_PADRAO = timedelta(minutes=15)


class Janela(NamedTuple):
    """Intervalo `[inicio, fim)` em UTC."""

    inicio: datetime
    fim: datetime


class Slot(NamedTuple):
    """Horário que cabe: `[inicio, fim)` em UTC, com a duração do serviço."""

    inicio: datetime
    fim: datetime


def janelas_do_dia(professional: Professional, data: date) -> list[Janela]:
    """Janelas de atendimento do profissional na data, em UTC e em ordem.

    Se a data tem exceção: fechado → nenhuma; janelas especiais → só elas. Senão, a semana
    padrão do dia. Cada horário local vira UTC no fuso da barbearia **nessa data**, então o
    mesmo "9h às 18h" dá offsets diferentes em janeiro e em julho num fuso com horário de
    verão. Nas mudanças de horário vale o relógio da parede: na noite em que os relógios
    adiantam, "1h às 4h" dura 2 h reais (a hora pulada não existe e cai na seguinte); na
    noite em que atrasam, "1h às 3h" dura 3 h (a hora repetida conta na primeira
    ocorrência). Uma janela que encolheria a nada é descartada.
    """
    excecoes = list(AvailabilityException.objects.filter(professional=professional, date=data))
    semana = (
        []
        if excecoes
        else list(Availability.objects.filter(professional=professional, weekday=data.weekday()))
    )
    return _janelas(data, professional.tenant.tzinfo, excecoes, semana)


def _janelas(
    data: date,
    fuso: tzinfo,
    excecoes: Sequence[AvailabilityException],
    semana: Sequence[Availability],
) -> list[Janela]:
    """Regra pura de `janelas_do_dia`: `excecoes` são as da data, `semana` as do weekday dela
    (só olhada se não há exceção). Não consulta o banco."""
    if any(excecao.is_closed for excecao in excecoes):
        return []
    pares = windows_of(excecoes if excecoes else semana)
    janelas: list[Janela] = []
    for start, end in pares:
        janela = Janela(_em_utc(data, start, fuso), _em_utc(data, end, fuso))
        if janela.fim > janela.inicio:
            janelas.append(janela)
    return sorted(janelas)


def dias_com_atendimento(
    profissionais: Sequence[Professional], primeiro: date, quantos: int
) -> list[date]:
    """Datas de `primeiro` por `quantos` dias em que algum profissional tem janela (mesma regra
    de `janelas_do_dia`). Não olha reservas: é "há atendimento", não "há vaga". Carrega a
    agenda dos profissionais uma vez, em duas consultas."""
    if not profissionais or quantos < 1:
        return []
    ultimo = primeiro + timedelta(days=quantos - 1)
    semanas: dict[tuple[int, int], list[Availability]] = {}
    for janela in Availability.objects.filter(professional__in=profissionais):
        semanas.setdefault((janela.professional_id, janela.weekday), []).append(janela)
    excecoes: dict[tuple[int, date], list[AvailabilityException]] = {}
    for excecao in AvailabilityException.objects.filter(
        professional__in=profissionais, date__gte=primeiro, date__lte=ultimo
    ):
        excecoes.setdefault((excecao.professional_id, excecao.date), []).append(excecao)
    dias: list[date] = []
    for i in range(quantos):
        dia = primeiro + timedelta(days=i)
        if any(
            _janelas(
                dia,
                p.tenant.tzinfo,
                excecoes.get((p.pk, dia), []),
                semanas.get((p.pk, dia.weekday()), []),
            )
            for p in profissionais
        ):
            dias.append(dia)
    return dias


def _em_utc(data: date, hora: time, fuso: tzinfo) -> datetime:
    # fold=0: hora inexistente (relógio adiantou) usa o offset de antes da virada, o que a
    # empurra para a hora seguinte; hora ambígua (relógio atrasou) é a primeira ocorrência.
    return datetime.combine(data, hora, tzinfo=fuso).astimezone(UTC)


def horarios_livres(
    professional: Professional,
    service: Service,
    data: date,
    agora: datetime | None = None,
    passo: timedelta = PASSO_PADRAO,
    *,
    substituir: Booking | None = None,
) -> list[Slot]:
    """Horários em que o serviço cabe na agenda do profissional nessa data, em UTC.

    Parte das janelas de `janelas_do_dia`, tira as reservas ativas (#14) e fatia o que sobra
    de `passo` em `passo` a partir do início de cada janela; só entra o horário em que a
    duração inteira cabe na janela e não cruza reserva. Respeita a antecedência mínima e o
    horizonte da barbearia (`Tenant.booking_min_notice_minutes` e `booking_horizon_days`),
    contados a partir de `agora`. No passado ou fora do horizonte, não há horários.
    """
    tenant = professional.tenant
    agora = agora or timezone.now()
    hoje = agora.astimezone(tenant.tzinfo).date()
    if data < hoje or data > hoje + timedelta(days=tenant.booking_horizon_days):
        return []
    janelas = janelas_do_dia(professional, data)
    if not janelas:
        return []
    duracao = timedelta(minutes=service.duration_minutes)
    minimo = agora + timedelta(minutes=tenant.booking_min_notice_minutes)
    ocupados = reservas_ativas(professional, janelas[0].inicio, janelas[-1].fim)
    # Na remarcação o serviço libera a reserva original na mesma transação.
    if (
        substituir
        and substituir.professional_id == professional.pk
        and substituir.tenant_id == professional.tenant_id
        and substituir.service_id == service.pk
    ):
        ocupados = [slot for slot in ocupados if slot != substituir.slot]
    livres: list[Slot] = []
    for janela in janelas:
        inicio = janela.inicio
        while inicio + duracao <= janela.fim:
            fim = inicio + duracao
            cruza = any(ocupado.lower < fim and inicio < ocupado.upper for ocupado in ocupados)
            if inicio >= minimo and not cruza:
                livres.append(Slot(inicio, fim))
            inicio += passo
    return livres


def reservas_ativas(professional: Professional, inicio: datetime, fim: datetime) -> list[Any]:
    """Slots das reservas que ocupam horário do profissional e cruzam `[inicio, fim)`."""
    return list(
        Booking.objects.filter(
            professional=professional,
            status__in=ACTIVE_STATUSES,
            slot__overlap=DateTimeTZRange(inicio, fim, "[)"),
        ).values_list("slot", flat=True)
    )

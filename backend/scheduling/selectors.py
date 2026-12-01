"""Leitura da agenda: o que a semana padrão e as exceções dizem de um dia, em UTC.

Roda dentro do tenant do profissional (a view já está nele; task e comando usam
`tenant_context`). Horários livres (#15) e reserva (#14) partem de `janelas_do_dia`.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, tzinfo
from typing import NamedTuple

from catalog.models import Professional

from .models import Availability, AvailabilityException, windows_of


class Janela(NamedTuple):
    """Intervalo `[inicio, fim)` em UTC."""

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
    if any(excecao.is_closed for excecao in excecoes):
        return []
    if excecoes:
        pares = windows_of(excecoes)
    else:
        pares = windows_of(
            Availability.objects.filter(professional=professional, weekday=data.weekday())
        )
    fuso = professional.tenant.tzinfo
    janelas: list[Janela] = []
    for start, end in pares:
        janela = Janela(_em_utc(data, start, fuso), _em_utc(data, end, fuso))
        if janela.fim > janela.inicio:
            janelas.append(janela)
    return sorted(janelas)


def _em_utc(data: date, hora: time, fuso: tzinfo) -> datetime:
    # fold=0: hora inexistente (relógio adiantou) usa o offset de antes da virada, o que a
    # empurra para a hora seguinte; hora ambígua (relógio atrasou) é a primeira ocorrência.
    return datetime.combine(data, hora, tzinfo=fuso).astimezone(UTC)

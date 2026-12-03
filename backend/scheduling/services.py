"""Casos de uso da reserva (#16): criar, cancelar e remarcar.

Nenhuma view grava `Booking` direto: a API, o painel e o agente (v0.3) passam por aqui. Cada
função roda numa transação só e responde com as exceções de `scheduling.exceptions`; quem
pode chamar cada uma (cliente pelo token, profissional na própria agenda, dono em tudo) é
decisão da camada de cima, que diz `forcar=True` quando o prazo do cliente não se aplica.

Roda dentro do tenant (`require_tenant()`), como os selectors.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Role, User, validate_e164
from catalog.models import Professional, Service
from tenants.context import TenantMismatch, require_tenant
from tenants.models import Tenant

from .exceptions import (
    HorarioForaDaAgenda,
    HorarioIndisponivel,
    PrazoDeCancelamentoVencido,
    ReservaNaoAtiva,
    ServicoNaoAtendido,
)
from .models import ACTIVE_STATUSES, Booking, BookingSource, BookingStatus
from .selectors import Slot, horarios_livres, reservas_ativas


class ReservaFeita(NamedTuple):
    """Resultado de `criar_reserva`. `repetida` quando o mesmo pedido já tinha sido feito
    (ADR 0005): a reserva devolvida é a que já existia, e a API só emite um token novo."""

    reserva: Booking
    repetida: bool


def criar_reserva(
    *,
    professional: Professional,
    service: Service,
    inicio: datetime,
    phone: str,
    name: str = "",
    source: str = BookingSource.LINK,
    agora: datetime | None = None,
) -> ReservaFeita:
    """Reserva `service` com `professional` começando em `inicio` para o cliente de `phone`.

    O cliente é a conta `role=client` do telefone nesta barbearia; sem conta, nasce uma sem
    senha (ADR 0005) na mesma transação. Só entra horário que `horarios_livres` (#15)
    oferece: `HorarioIndisponivel` quando já há reserva ativa cruzando, `HorarioForaDaAgenda`
    nos demais casos (fora da janela, fora da grade, sem antecedência, além do horizonte).
    O mesmo pedido repetido (mesmo telefone, profissional, serviço e horário, reserva ainda
    ativa) devolve a reserva existente com `repetida=True`, também quando duas requisições
    iguais chegam juntas. Telefone fora do E.164 levanta o `ValidationError` do Django.
    """
    tenant = require_tenant()
    _mesma_barbearia(tenant, professional, service)
    phone = phone.strip()
    validate_e164(phone)
    agora = agora or timezone.now()

    with transaction.atomic():
        cliente = User.objects.filter(tenant=tenant, phone=phone).first()
        if cliente is not None:
            igual = _reserva_igual(cliente, professional, service, inicio)
            if igual is not None:
                return ReservaFeita(igual, repetida=True)
        slot = _slot_valido(professional, service, inicio, agora)
        if cliente is None:
            cliente = _criar_cliente(tenant, phone, name)
        elif name and not cliente.name:
            cliente.name = name
            cliente.save(update_fields=["name"])
        try:
            reserva = _gravar(professional, cliente, service, slot, BookingStatus.CONFIRMED, source)
        except HorarioIndisponivel:
            # Outra transação com o mesmo pedido acabou de confirmar: é a mesma reserva.
            igual = _reserva_igual(cliente, professional, service, inicio)
            if igual is None:
                raise
            return ReservaFeita(igual, repetida=True)
    return ReservaFeita(reserva, repetida=False)


def cancelar_reserva(
    reserva: Booking, *, forcar: bool = False, agora: datetime | None = None
) -> Booking:
    """Cancela uma reserva ativa e libera o horário na hora.

    O cliente só cancela até `Tenant.booking_cancel_min_hours` antes do início
    (`PrazoDeCancelamentoVencido`); `forcar=True` (dono, profissional) ignora o prazo.
    Reserva já cancelada, atendida ou com falta: `ReservaNaoAtiva`. A linha é travada
    (`SELECT ... FOR UPDATE`), então dois cancelamentos juntos não se atropelam.
    """
    agora = agora or timezone.now()
    with transaction.atomic():
        atual = _travar_ativa(reserva, forcar=forcar, agora=agora)
        atual.status = BookingStatus.CANCELLED
        atual.save(update_fields=["status", "updated_at"])
    return atual


def remarcar_reserva(
    reserva: Booking,
    novo_inicio: datetime,
    *,
    forcar: bool = False,
    agora: datetime | None = None,
    source: str | None = None,
) -> Booking:
    """Cancela `reserva` e cria outra no `novo_inicio`, para o mesmo cliente, profissional e
    serviço, numa transação só: se o novo horário não serve, nada muda e a original continua
    ativa. Devolve a reserva nova; a original fica `cancelled`. Mesmo prazo do cancelamento.
    """
    agora = agora or timezone.now()
    with transaction.atomic():
        atual = _travar_ativa(reserva, forcar=forcar, agora=agora)
        status, origem = atual.status, source or atual.source
        atual.status = BookingStatus.CANCELLED
        atual.save(update_fields=["status", "updated_at"])
        # O horário que acabou de vagar já conta como livre aqui (mesma transação), então
        # remarcar para o mesmo horário também funciona.
        slot = _slot_valido(atual.professional, atual.service, novo_inicio, agora)
        return _gravar(atual.professional, atual.customer, atual.service, slot, status, origem)


# --- apoio -----------------------------------------------------------------------------------


def _mesma_barbearia(tenant: Tenant, professional: Professional, service: Service) -> None:
    for obj in (professional, service):
        if obj.tenant_id != tenant.pk:
            raise TenantMismatch(
                f"{type(obj).__name__} pertence ao tenant {obj.tenant_id}, "
                f"mas o corrente é {tenant.pk}"
            )


def _criar_cliente(tenant: Tenant, phone: str, name: str) -> User:
    try:
        with transaction.atomic():
            # Sem senha: o cliente entra pelo token da reserva (ADR 0005).
            return User.objects.create_user(phone, None, tenant=tenant, name=name, role=Role.CLIENT)
    except IntegrityError:
        # Outra requisição criou a conta deste telefone no meio do caminho.
        return User.objects.get(tenant=tenant, phone=phone)


def _reserva_igual(
    cliente: User, professional: Professional, service: Service, inicio: datetime
) -> Booking | None:
    reserva: Booking | None = (
        Booking.objects.filter(
            customer=cliente,
            professional=professional,
            service=service,
            status__in=ACTIVE_STATUSES,
            slot__startswith=inicio.astimezone(UTC),
        )
        .order_by("id")
        .first()
    )
    return reserva


def _slot_valido(
    professional: Professional, service: Service, inicio: datetime, agora: datetime
) -> Slot:
    """O `Slot` de `inicio` com a duração do serviço, se `horarios_livres` o oferece."""
    if timezone.is_naive(inicio):
        raise ValueError("inicio precisa ter fuso horário")
    if not professional.is_active or not service.is_active:
        raise ServicoNaoAtendido()
    restrito = service.professionals.exists()
    if restrito and not service.professionals.filter(pk=professional.pk).exists():
        raise ServicoNaoAtendido()
    inicio = inicio.astimezone(UTC)
    slot = Slot(inicio, inicio + timedelta(minutes=service.duration_minutes))
    data = inicio.astimezone(professional.tenant.tzinfo).date()
    if slot in horarios_livres(professional, service, data, agora):
        return slot
    if reservas_ativas(professional, slot.inicio, slot.fim):
        raise HorarioIndisponivel()
    raise HorarioForaDaAgenda()


def _gravar(
    professional: Professional,
    cliente: User,
    service: Service,
    slot: Slot,
    status: str,
    source: str,
) -> Booking:
    # A constraint de exclusão decide a disputa entre transações; `save()` traduz em
    # `HorarioIndisponivel`.
    reserva: Booking = Booking.objects.create(
        professional=professional,
        customer=cliente,
        service=service,
        slot=(slot.inicio, slot.fim),
        status=status,
        source=source,
    )
    return reserva


def _travar_ativa(reserva: Booking, *, forcar: bool, agora: datetime) -> Booking:
    """Relê a reserva com lock, no tenant corrente, e confere que ainda dá para mexer nela."""
    atual: Booking = (
        Booking.objects.select_for_update(of=("self",))
        .select_related("professional", "service", "customer")
        .get(pk=reserva.pk)
    )
    if not atual.is_active:
        raise ReservaNaoAtiva()
    if not forcar:
        tenant = require_tenant()
        limite = atual.slot.lower - timedelta(hours=tenant.booking_cancel_min_hours)
        if agora > limite:
            raise PrazoDeCancelamentoVencido()
    return atual

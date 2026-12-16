"""Casos de uso da reserva (#16): criar, cancelar e remarcar.

Nenhuma view grava `Booking` direto: a API, o painel e o agente (v0.3) passam por aqui. Cada
função roda numa transação só e responde com as exceções de `scheduling.exceptions`; quem
pode chamar cada uma (cliente pelo token, profissional na própria agenda, dono em tudo) é
decisão da camada de cima, que diz `forcar=True` quando o prazo do cliente não se aplica.

Roda dentro do tenant (`require_tenant()`), como os selectors.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import NamedTuple
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from accounts.models import Role, User, validate_e164
from catalog.models import Professional, Service
from tenants.context import TenantMismatch, require_tenant
from tenants.models import Tenant

from .exceptions import (
    HorarioForaDaAgenda,
    HorarioIndisponivel,
    OperacaoDivergente,
    PrazoDeCancelamentoVencido,
    ReservaAlterada,
    ReservaNaoAtiva,
    ServicoNaoAtendido,
    TelefoneDeEquipe,
)
from .models import ACTIVE_STATUSES, Booking, BookingOperation, BookingSource, BookingStatus
from .selectors import Slot, horarios_livres, reservas_ativas


class ReservaFeita(NamedTuple):
    """Resultado de `criar_reserva`. `repetida` quando o mesmo pedido já tinha sido feito
    (ADR 0005): a reserva devolvida é a que já existia, e a API a responde sem token novo
    (decisão de 03/12; o reenvio do link fica para o WhatsApp da v0.3)."""

    reserva: Booking
    repetida: bool


def assinatura_operacao(pedido: tuple[object, ...]) -> str:
    return salted_hmac(
        "scheduling.operation", json.dumps(pedido, separators=(",", ":")), algorithm="sha256"
    ).hexdigest()


def executar_uma_vez(
    chave: UUID | None,
    pedido: tuple[object, ...],
    executar: Callable[[], ReservaFeita],
    *,
    cancelamento: bool = False,
    autorizar: Callable[[], None] | None = None,
) -> ReservaFeita:
    """A chave não concede acesso à reserva. Se a autorização exige travar a agenda,
    confira o vínculo depois da trava da chave e antes até de devolver um resultado anterior.

    A trava transacional do Postgres cobre a ausência inicial do registro. O resultado e
    a escrita da agenda confirmam juntos. Falha antes do commit libera a chave para retry.
    """
    if chave is None and autorizar is None:
        return executar()
    tenant = require_tenant()
    with transaction.atomic():
        if chave is not None:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    [f"booking-operation:{tenant.pk}:{chave}"],
                )
        if autorizar is not None:
            autorizar()
        if chave is None:
            return executar()
        assinatura = assinatura_operacao(pedido)
        anterior = BookingOperation.objects.filter(key=chave).first()
        if anterior is not None:
            if assinatura != anterior.fingerprint:
                raise OperacaoDivergente()
            reserva = Booking.objects.get(pk=anterior.booking_id)
            # Nunca anunciar como confirmado um resultado cancelado ou já substituído.
            if not cancelamento and not reserva.is_active:
                raise ReservaAlterada()
            return ReservaFeita(reserva, repetida=True)
        feita = executar()
        BookingOperation.objects.create(key=chave, fingerprint=assinatura, booking=feita.reserva)
        return feita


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
    senha (ADR 0005) na mesma transação, e `name` só entra nela: quem já tem conta não tem
    o perfil alterado por um pedido público, que ainda não provou controlar o telefone.
    Telefone de dono ou profissional é `TelefoneDeEquipe`. Só entra horário que
    `horarios_livres` (#15) oferece: `HorarioIndisponivel` quando já há reserva ativa cruzando,
    `HorarioForaDaAgenda` nos demais casos (fora da janela, fora da grade, sem antecedência,
    além do horizonte). O mesmo pedido repetido (mesmo telefone, profissional, serviço e
    horário, reserva ainda ativa) devolve a reserva existente com `repetida=True`, também
    quando duas requisições iguais chegam juntas. Telefone fora do E.164 levanta o
    `ValidationError` do Django; `inicio` sem fuso, `ValueError`.

    A agenda do profissional fica travada durante a transação (o mesmo lock das escritas de
    agenda): uma edição de janela não passa entre a checagem do horário e a gravação.
    """
    tenant = require_tenant()
    _mesma_barbearia(tenant, professional, service)
    _exigir_fuso(inicio)
    phone = phone.strip()
    validate_e164(phone)
    agora = agora or timezone.now()

    with transaction.atomic():
        _travar_agenda(professional.pk)
        professional, service = _reler_catalogo(professional, service)
        cliente = _cliente_por_telefone(tenant, phone)
        if cliente is not None:
            igual = _reserva_igual(cliente, professional, service, inicio)
            if igual is not None:
                return ReservaFeita(igual, repetida=True)
        try:
            slot = _slot_valido(professional, service, inicio, agora)
        except HorarioIndisponivel:
            # O horário pode estar tomado pelo mesmo pedido, confirmado por outra transação
            # depois da leitura do cliente acima.
            return _ou_repetida(tenant, phone, professional, service, inicio)
        if cliente is None:
            cliente = _criar_cliente(tenant, phone, name)
        try:
            reserva = _gravar(professional, cliente, service, slot, BookingStatus.CONFIRMED, source)
        except HorarioIndisponivel:
            return _ou_repetida(tenant, phone, professional, service, inicio)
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
    ativa. Devolve a reserva nova; a original fica `cancelled` com `rescheduled_to` apontando
    para a nova, e é por essa ligação que o link antigo do cliente continua valendo
    (`tokens.reserva_do_token`). Mesmo prazo do cancelamento. Para o mesmo início,
    mantém a reserva atual sem criar outra.

    Trava a agenda do profissional antes da reserva: duas remarcações cruzadas (cada uma para
    o horário da outra) entram em fila em vez de se bloquearem no banco, e a segunda recebe
    `HorarioIndisponivel` como qualquer outra.
    """
    _exigir_fuso(novo_inicio)
    agora = agora or timezone.now()
    with transaction.atomic():
        _travar_agenda(reserva.professional_id)
        atual = _travar_ativa(reserva, forcar=forcar, agora=agora)
        # Um reenvio legado pelo link que já aponta para a nova reserva não cria outro elo.
        if atual.slot.lower == novo_inicio.astimezone(UTC):
            return atual
        status, origem = atual.status, source or atual.source
        atual.status = BookingStatus.CANCELLED
        atual.save(update_fields=["status", "updated_at"])
        # O horário liberado nesta transação pode se sobrepor ao novo.
        slot = _slot_valido(atual.professional, atual.service, novo_inicio, agora)
        nova = _gravar(atual.professional, atual.customer, atual.service, slot, status, origem)
        atual.rescheduled_to = nova
        atual.save(update_fields=["rescheduled_to", "updated_at"])
        return nova


# --- apoio -----------------------------------------------------------------------------------


def _mesma_barbearia(tenant: Tenant, professional: Professional, service: Service) -> None:
    for obj in (professional, service):
        if obj.tenant_id != tenant.pk:
            raise TenantMismatch(
                f"{type(obj).__name__} pertence ao tenant {obj.tenant_id}, "
                f"mas o corrente é {tenant.pk}"
            )


def _exigir_fuso(inicio: datetime) -> None:
    """Antes de qualquer comparação: um `inicio` sem fuso seria lido no fuso do servidor e
    poderia até bater com uma reserva existente."""
    if timezone.is_naive(inicio):
        raise ValueError("inicio precisa ter fuso horário")


def _travar_agenda(professional_id: int) -> None:
    """`SELECT ... FOR UPDATE` na linha do profissional, o mesmo lock que as escritas de agenda
    (`AgendaSerializer.lock_for_write`) usam: reservas e edições de janela do mesmo profissional
    entram em fila. Fora do tenant corrente a linha não existe e nada é travado; quem chamou
    falha logo depois no próprio objeto."""
    list(Professional.objects.select_for_update().filter(pk=professional_id).values_list("pk"))


def _reler_catalogo(professional: Professional, service: Service) -> tuple[Professional, Service]:
    """Dentro do lock: quem chamou resolveu profissional e serviço antes da transação, e uma
    edição do catálogo (desativar, mudar a duração) pode ter entrado no meio. A checagem do
    horário usa o que está no banco agora."""
    atual_prof: Professional = Professional.objects.select_related("tenant").get(pk=professional.pk)
    atual_serv: Service = Service.objects.get(pk=service.pk)
    return atual_prof, atual_serv


def _cliente_por_telefone(tenant: Tenant, phone: str) -> User | None:
    """A conta deste telefone na barbearia, se houver; só serve se for `client`."""
    cliente: User | None = User.objects.filter(tenant=tenant, phone=phone).first()
    if cliente is not None and cliente.role != Role.CLIENT:
        raise TelefoneDeEquipe()
    return cliente


def _criar_cliente(tenant: Tenant, phone: str, name: str) -> User:
    try:
        with transaction.atomic():
            # Sem senha: o cliente entra pelo token da reserva (ADR 0005).
            return User.objects.create_user(phone, None, tenant=tenant, name=name, role=Role.CLIENT)
    except (IntegrityError, ValidationError) as erro:
        # Em agendas diferentes a outra conta pode aparecer antes de full_clean()
        # (ValidationError) ou entre a validação e o INSERT (IntegrityError).
        if isinstance(erro, ValidationError):
            if (
                not hasattr(erro, "error_dict")
                or not set(erro.error_dict) <= {"login_key", "__all__"}
                or any(
                    item.code not in ("unique", "unique_together")
                    for erros in erro.error_dict.values()
                    for item in erros
                )
            ):
                raise
        else:
            causa = getattr(erro.__cause__, "diag", None)
            if getattr(causa, "constraint_name", None) not in {
                "accounts_user_login_key_key",
                "accounts_user_tenant_phone_uniq",
            }:
                raise
        cliente = _cliente_por_telefone(tenant, phone)
        if cliente is None:
            raise
        return cliente


def _ou_repetida(
    tenant: Tenant, phone: str, professional: Professional, service: Service, inicio: datetime
) -> ReservaFeita:
    """Depois de um `HorarioIndisponivel`: se quem ocupa o horário é este mesmo pedido,
    confirmado por outra transação, devolve-o como repetido; senão, o erro segue."""
    cliente = _cliente_por_telefone(tenant, phone)
    igual = _reserva_igual(cliente, professional, service, inicio) if cliente else None
    if igual is None:
        raise HorarioIndisponivel()
    return ReservaFeita(igual, repetida=True)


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
        service_label=service.name,
        professional_label=professional.display_name,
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

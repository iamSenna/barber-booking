"""Token assinado da reserva (ADR 0005, item 4): o "meu horário" do cliente sem senha.

Um token aponta para uma reserva só, de uma barbearia só, e vale até o fim do horário dela.
É assinado com a `SECRET_KEY` (`django.core.signing`), então ninguém forja um nem troca o
`booking_id` de dentro. Não dá acesso a mais nada: nem às outras reservas do mesmo telefone
(isso é a sessão de cliente da v0.3) nem a uma reserva de outra barbearia.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.core import signing
from django.utils import timezone

from tenants.context import require_tenant

from .models import Booking

# Separa estes tokens de qualquer outro uso do `signing` com a mesma SECRET_KEY.
SALT = "scheduling.booking"


class TokenInvalido(Exception):
    """Assinatura errada, token vencido, de outra barbearia ou de reserva que não existe."""

    code = "token_invalido"

    def __init__(self) -> None:
        super().__init__("Este link de reserva não vale mais.")


def token_da_reserva(reserva: Booking) -> str:
    """Token para `reserva`, válido até o fim do horário dela (`slot.upper`)."""
    payload = {
        "booking_id": reserva.pk,
        "tenant_id": reserva.tenant_id,
        "exp": int(reserva.slot.upper.timestamp()),
    }
    return signing.dumps(payload, salt=SALT, compress=False)


def reserva_do_token(token: str, agora: datetime | None = None) -> Booking:
    """A reserva do token, no tenant corrente; qualquer problema é `TokenInvalido`.

    O tenant do token tem que ser o do host: um link do `ryu` não abre nada em `ken`, mesmo
    que os ids coincidam. O `exp` vem assinado, então não precisa reler o horário.
    """
    agora = agora or timezone.now()
    try:
        payload: Any = signing.loads(token, salt=SALT)
    except signing.BadSignature:
        raise TokenInvalido() from None
    if not isinstance(payload, dict):
        raise TokenInvalido()
    booking_id, tenant_id, exp = (
        payload.get("booking_id"),
        payload.get("tenant_id"),
        payload.get("exp"),
    )
    if not (isinstance(booking_id, int) and isinstance(tenant_id, int) and isinstance(exp, int)):
        raise TokenInvalido()
    if tenant_id != require_tenant().pk or exp < int(agora.timestamp()):
        raise TokenInvalido()
    reserva: Booking | None = (
        Booking.objects.select_related("professional", "service", "customer", "tenant")
        .filter(pk=booking_id)
        .first()
    )
    if reserva is None:
        raise TokenInvalido()
    return reserva

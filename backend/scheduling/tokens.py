"""Token assinado da reserva (ADR 0005, item 4): o "meu horário" do cliente sem senha.

Um token aponta para uma reserva só, de uma barbearia só. É assinado com a `SECRET_KEY`
(`django.core.signing`), então ninguém forja um nem troca o `booking_id` de dentro. Não dá
acesso a mais nada: nem às outras reservas do mesmo telefone (isso é a sessão de cliente da
v0.3) nem a uma reserva de outra barbearia.

Remarcar cancela a reserva e cria outra (`services.remarcar_reserva`), e a cancelada guarda
`rescheduled_to`. O token segue essa cadeia até a reserva vigente (decisão de 07/12/2026): o
link que o cliente guardou no WhatsApp continua abrindo, cancelando e remarcando o horário
dele, qualquer que seja o número de remarcações. Por isso a validade não vem assinada no
token: ela é o fim do horário da reserva em que a cadeia termina.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.core import signing
from django.db.models import QuerySet
from django.utils import timezone

from tenants.context import require_tenant

from .models import Booking

# Separa estes tokens de qualquer outro uso do `signing` com a mesma SECRET_KEY.
SALT = "scheduling.booking"

# `Signer` puro, sem carimbo de hora: a validade não é do token (ver acima) e assim o token
# de uma reserva é sempre a mesma string. `GET /bookings/{id}` devolve exatamente o que o
# POST devolveu, e o link que a equipe reenvia é o mesmo que o cliente já tem (issue #35).
_ASSINADOR = signing.Signer(salt=SALT)

# Uma cadeia mais longa que isto só sai de dado corrompido (a API cria um elo por remarcação).
MAX_ELOS = 100


class TokenInvalido(Exception):
    """Assinatura errada, token vencido, de outra barbearia ou de reserva que não existe."""

    code = "token_invalido"

    def __init__(self) -> None:
        super().__init__("Este link de reserva não vale mais.")


def token_da_reserva(reserva: Booking) -> str:
    """Token para `reserva`. Vale enquanto a reserva (ou a que a substituir) não terminou."""
    payload = {"booking_id": reserva.pk, "tenant_id": reserva.tenant_id}
    token: str = _ASSINADOR.sign_object(payload, compress=False)
    return token


def reserva_do_token(token: str, agora: datetime | None = None) -> Booking:
    """A reserva vigente do token, no tenant corrente; qualquer problema é `TokenInvalido`.

    O tenant do token tem que ser o do host: um link do `ryu` não abre nada em `ken`, mesmo
    que os ids coincidam. Se a reserva do token foi remarcada, devolve a que está no fim da
    cadeia de `rescheduled_to`. Vencido é quando essa reserva já terminou (`slot.upper`).
    """
    agora = agora or timezone.now()
    try:
        payload: Any = _ASSINADOR.unsign_object(token)
    except (signing.BadSignature, ValueError):
        # ValueError: assinatura certa sobre um conteúdo que não é base64/JSON (um token com
        # carimbo de hora da mesma chave, por exemplo); também é "este link não vale".
        raise TokenInvalido() from None
    if not isinstance(payload, dict):
        raise TokenInvalido()
    booking_id, tenant_id = payload.get("booking_id"), payload.get("tenant_id")
    if not (isinstance(booking_id, int) and isinstance(tenant_id, int)):
        raise TokenInvalido()
    if tenant_id != require_tenant().pk:
        raise TokenInvalido()
    reserva = _vigente(_reservas().filter(pk=booking_id).first())
    if reserva.slot.upper <= agora:
        raise TokenInvalido()
    return reserva


def _reservas() -> QuerySet[Booking]:
    # `Booking.objects` já está no tenant do host: um elo de outra barbearia "não existe".
    return Booking.objects.select_related("professional", "service", "customer", "tenant")


def _vigente(reserva: Booking | None) -> Booking:
    """Segue `rescheduled_to` até a reserva que substituiu as anteriores."""
    vistos: set[int] = set()
    while reserva is not None and reserva.rescheduled_to_id is not None:
        vistos.add(reserva.pk)
        if reserva.rescheduled_to_id in vistos or len(vistos) > MAX_ELOS:
            raise TokenInvalido()  # cadeia corrompida (ciclo): nada a mostrar com segurança
        reserva = _reservas().filter(pk=reserva.rescheduled_to_id).first()
    if reserva is None:
        raise TokenInvalido()
    return reserva

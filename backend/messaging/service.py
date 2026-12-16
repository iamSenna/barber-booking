"""Reenvio iniciado pela equipe. O navegador nunca escolhe o destinatário ou o texto."""

import hashlib
import json
from datetime import timedelta
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from rest_framework import serializers
from rest_framework.response import Response

from accounts.models import Role
from messaging.pilot import permits
from scheduling.models import Booking
from scheduling.tokens import token_da_reserva

from . import access, reminders
from .channels import active
from .models import AccessCode, Channel, Consent, Dispatch

STATES = (
    "pending",
    "queued",
    "sending",
    "unknown",
    "accepted",
    "delivered",
    "expired",
    "failed",
    "revoked",
)


class LinkDeliverySerializer(serializers.Serializer[Any]):
    enabled = serializers.BooleanField()
    state = serializers.ChoiceField(choices=STATES, allow_null=True)


def fingerprint(booking: Booking) -> str:
    return hashlib.sha256(
        json.dumps(
            [
                booking.pk,
                booking.customer_id,
                booking.customer.phone,
                token_da_reserva(booking),
                settings.TENANT_BASE_DOMAINS[0],
            ]
        ).encode()
    ).hexdigest()


@sensitive_variables()
def payload(job: Dispatch) -> dict[str, Any]:
    """Reler após a consulta de recuperação, imediatamente antes do POST."""
    if not active(Channel.objects.get(pk=job.channel_id)):
        return {}
    if job.purpose == "agent_reply" and job.turn_id:
        from .agent.engine import reply

        outbound = reply(job)
        if not outbound:
            return {}
        recipient, text = outbound
    elif job.purpose == "login_code" and job.access_id:
        message = access.login_message(job.access_id)
        if not message:
            return {}
        recipient, text = message
    else:
        booking: Booking = Booking.objects.select_related("customer", "tenant").get(
            pk=job.booking_id
        )
        if (
            not booking.is_active
            or not booking.customer.is_active
            or booking.customer.role != Role.CLIENT
        ):
            return {}
        recipient = booking.customer.phone
        if job.purpose == "reminder":
            if not reminders.valid(job, booking):
                return {}
            when = booking.slot.lower.astimezone(booking.tenant.tzinfo)
            text = f"Lembrete do seu horário em {when:%d/%m às %H:%M}."
        elif job.purpose == "booking_link" and fingerprint(booking) == job.fingerprint:
            domain = settings.TENANT_BASE_DOMAINS[0].lstrip(".")
            link = f"https://{booking.tenant.slug}.{domain}/r/{token_da_reserva(booking)}"
            text = f"Meu horário: {link}"
        else:
            return {}
    if not permits(recipient, job.created_at):
        return {}
    return dict(
        project=job.channel.project,
        connection_id=str(job.channel.connection_id),
        generation=job.channel.generation,
        key=str(job.key),
        purpose=job.purpose,
        recipient=recipient,
        text=text,
        expires_at=int(job.expires_at.timestamp()),
    )


def link_status(booking: Booking) -> Response:
    channel = Channel.objects.filter(revoked_at=None).first()
    last = Dispatch.objects.filter(booking=booking, purpose="booking_link").order_by("-pk").first()
    return Response(
        {"enabled": bool(channel and active(channel)), "state": last.state if last else None}
    )


@transaction.atomic
def enqueue_link(
    booking: Booking, actor: int, key: UUID | None, *, self_service: bool = False
) -> Response:
    from .tasks import publish

    if not key:
        return Response({"detail": "Informe Idempotency-Key."}, status=400)
    channel = Channel.objects.select_for_update().filter(revoked_at=None).first()
    if not channel or not active(channel):
        return Response({"detail": "Canal indisponível."}, status=409)
    current: Booking = (
        Booking.objects.select_for_update().select_related("customer").get(pk=booking.pk)
    )
    if self_service and current.customer_id != actor:
        return Response(status=404)
    previous = Dispatch.objects.filter(key=key).first()
    signature = fingerprint(current)
    if previous:
        if (
            previous.channel_id != channel.pk
            or previous.fingerprint != signature
            or previous.purpose != "booking_link"
            or previous.requested_by != actor
        ):
            return Response({"detail": "Esta chave já identifica outro pedido."}, status=409)
        return Response({"enabled": True, "state": previous.state}, status=202)
    now = timezone.now()
    if not current.is_active or current.slot.upper <= now:
        return Response({"detail": "Reserva encerrada."}, status=409)
    if (
        self_service
        and Dispatch.objects.filter(
            purpose="booking_link", requested_by=actor, created_at__gt=now - timedelta(minutes=15)
        ).count()
        >= 3
    ):
        return Response({"detail": "Aguarde para solicitar outro link."}, status=429)
    if Dispatch.objects.filter(
        booking=current,
        purpose="booking_link",
        state__in=("pending", "queued", "sending", "unknown", "accepted"),
    ).exists():
        return Response({"detail": "Confira o envio anterior antes de repetir."}, status=409)
    if self_service:
        Consent.objects.create(
            customer_id=actor,
            phone_hash=access.tag(current.customer.phone),
            purpose="booking_link",
            enabled=True,
        )
    job = Dispatch.objects.create(
        channel=channel,
        booking=current,
        requested_by=actor,
        key=key,
        fingerprint=signature,
        expires_at=min(current.slot.upper, now + timedelta(minutes=10)),
    )
    transaction.on_commit(lambda: publish(job.tenant_id, job.pk), robust=True)
    return Response({"enabled": True, "state": job.state}, status=202)


def apply_status(job: Dispatch, message_id: UUID, state: str) -> None:
    if job.message_id and job.message_id != message_id:
        raise ValueError("ID divergente")
    if state not in STATES[1:]:
        raise ValueError("Estado inválido")
    # Um recibo de entrega prevalece até sobre uma aceitação atrasada.
    if job.state in ("expired", "failed", "revoked", "delivered") or (
        job.state == "accepted" and state not in ("accepted", "delivered")
    ):
        return
    if job.state == "unknown" and state in ("queued", "sending"):
        return
    if job.state == "sending" and state == "queued":
        state = "sending"
    if job.attempts >= 12 and state in ("queued", "sending"):
        state = "unknown"
    job.message_id = message_id
    job.state = state
    job.due = None
    if state in ("queued", "sending", "accepted") and job.attempts < 12:
        job.due = timezone.now() + timedelta(seconds=min(2**job.attempts, 300))
    job.save()
    if job.access_id and state not in ("queued", "sending"):
        clear_code(job)


def clear_code(job: Dispatch) -> None:
    if job.access_id:
        query = AccessCode.objects.filter(pk=job.access_id, closed_at=None)
        if job.state in ("failed", "expired", "revoked"):
            query.update(envelope="", verifier="", closed_at=timezone.now())
        else:
            query.update(envelope="")

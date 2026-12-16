"""Webhook sem sessão. A assinatura cobre o relógio da tentativa e os bytes exatos."""

import hashlib
import hmac
import json
import re
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from django.db import InterfaceError, OperationalError, transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from messaging.pilot import permits, window
from tenants import current_tenant, tenant_context

from .agent.model import PROTECTED, control, sensitive
from .channels import credentials
from .models import Channel, Dispatch, Event
from .service import apply_status


def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def clean(value: Any, size: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > size or "\0" in value:
        raise ValueError
    value.encode()
    return value


def persist(channel: Channel, data: dict[str, Any]) -> JsonResponse:
    event_id = UUID(str(data["event_id"]))
    stamp = data["timestamp"]
    if type(stamp) is not int or not 0 < stamp <= time.time() + 300:
        raise ValueError
    kind = data["kind"]
    fields = {"version", "project", "connection_id", "generation", "event_id", "timestamp", "kind"}
    extra: dict[str, Any] = {}
    if kind == "message":
        fields.update(["sender", "text", "external_id"])
        extra = dict(
            sender=clean(data["sender"], 16),
            text=clean(data["text"], 4096),
            external_id=clean(data["external_id"], 200),
        )
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", extra["sender"]):
            raise ValueError
    elif kind == "status":
        fields.update(["key", "message_id", "state"])
    else:
        raise ValueError
    if set(data) != fields:
        raise ValueError
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    receipt = JsonResponse({"event_id": str(event_id)})
    conflict = JsonResponse({"error": "conflict"}, status=409)
    old = Event.objects.filter(channel=channel, event_id=event_id).first()
    if old:
        return receipt if old.fingerprint == digest else conflict
    if kind == "message":
        if not permits(extra["sender"], datetime.fromtimestamp(stamp, UTC)):
            # Não confirmar como entregue uma entrada em trânsito ao fechar a janela.
            pilot = window()
            if pilot and not pilot.current():
                return conflict
            return receipt
        existing = Event.objects.filter(channel=channel, external_id=extra["external_id"]).first()
        if existing:
            return conflict
    else:
        job = (
            Dispatch.objects.select_for_update()
            .filter(channel=channel, key=UUID(str(data["key"])))
            .first()
        )
        if not job or data["state"] not in (
            "accepted",
            "delivered",
            "unknown",
            "expired",
            "failed",
        ):
            return conflict
        try:
            apply_status(job, UUID(str(data["message_id"])), data["state"])
        except ValueError:
            return conflict
    if kind == "message" and sensitive(extra["text"]):
        # A impressão do evento já foi calculada sobre o conteúdo original.
        extra["text"] = "Falar com o barbeiro" if control(extra["text"]) == "human" else PROTECTED
    event = Event.objects.create(
        channel=channel,
        event_id=event_id,
        kind=kind,
        occurred_at=datetime.fromtimestamp(stamp, UTC),
        fingerprint=digest,
        **extra,
    )
    if kind == "message":
        from .agent.engine import receive

        receive(event)
    return receipt


@csrf_exempt
@require_POST
def webhook(request: HttpRequest) -> JsonResponse:
    denied = JsonResponse({"error": "unauthorized"}, status=403)
    try:
        if (
            request.content_type != "application/json"
            or not 0 < int(request.META.get("CONTENT_LENGTH") or 0) <= 65536
        ):
            raise ValueError
        raw = request.body
        stamp = request.headers.get("X-Timestamp", "")
        signature = request.headers.get("X-Signature", "")
        if (
            not re.fullmatch("[0-9]{10}", stamp)
            or abs(int(stamp) - time.time()) > 300
            or not re.fullmatch("[0-9a-f]{64}", signature)
        ):
            return denied
        data = json.loads(raw.decode(), object_pairs_hook=unique)
        c = credentials().get(data["connection_id"])
        if not c or not hmac.compare_digest(
            signature,
            hmac.digest(c.webhook_secret.encode(), stamp.encode() + b"." + raw, "sha256").hex(),
        ):
            return denied
        if (
            type(data["version"]) is not int
            or data["version"] != 1
            or type(data["generation"]) is not int
            or data["generation"] != c.generation
            or data["project"] != c.project
        ):
            return denied
        # Único ponto de roteamento fora do contexto, depois da autenticação.
        with transaction.atomic():
            channel = (
                Channel.all_tenants.select_related("tenant")
                .select_for_update(of=("self",))
                .filter(connection_id=c.connection_id, generation=c.generation)
                .first()
            )
            host = current_tenant()
            if not channel or not c.matches(channel) or (host and host.pk != channel.tenant_id):
                return denied
            with tenant_context(channel.tenant):
                return persist(channel, data)
    except (InterfaceError, OperationalError):
        return JsonResponse({"error": "temporarily_unavailable"}, status=503)
    except (ValueError, TypeError, KeyError, RecursionError):
        return JsonResponse({"error": "invalid_event"}, status=400)

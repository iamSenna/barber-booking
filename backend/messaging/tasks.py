"""PostgreSQL é a fonte de pendências. O broker leva apenas IDs."""

import http.client
import json
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from tenants import tenant_context
from tenants.models import Tenant

from . import reminders
from .channels import Credentials, active
from .models import AccessCode, Channel, Dispatch
from .service import apply_status, clear_code, payload


def publish(tenant_id: int, job_id: int) -> None:
    deliver.apply_async(args=(tenant_id, job_id), retry=False, expires=60)


@shared_task(name="messaging.sweep")
def sweep() -> None:
    # Varredura de plataforma, sem carregar dados dos clientes.
    for tenant_id, pk in (
        Dispatch.all_tenants.filter(due__lte=timezone.now())
        .order_by("due")
        .values_list("tenant_id", "pk")[:100]
    ):
        publish(tenant_id, pk)


@sensitive_variables()
def request(
    c: Credentials, path: str, body: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    url = urlsplit(settings.MESSAGING_URL)
    if not url.hostname:
        raise ValueError
    cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = cls(url.hostname, url.port, timeout=5)
    try:
        conn.request(
            "POST" if body else "GET",
            "/v1/messages" + path,
            json.dumps(body) if body else None,
            {"Authorization": "Bearer " + c.token, "Content-Type": "application/json"},
        )
        response = conn.getresponse()
        if response.status not in (200, 202):
            return response.status, {}
        raw = response.read(4097)
        if len(raw) > 4096 or response.length not in (0, None):
            raise ValueError
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError
        return response.status, data
    finally:
        conn.close()


@sensitive_variables()
def exchange(c: Credentials, job: Dispatch) -> tuple[int, dict[str, Any]]:
    if job.message_id:
        return request(c, f"/{job.message_id}")
    if job.attempts > 1:
        code, result = request(c, f"/by-key/{job.key}")
        if code != 404:
            return code, result
    if job.expires_at <= timezone.now():
        return 410, {}
    data = payload(job)
    if not data:
        return 410, {}
    return request(c, "", data)


@shared_task(name="messaging.deliver")
def deliver(tenant_id: int, job_id: int) -> None:
    tenant = Tenant.objects.filter(pk=tenant_id).first()
    if tenant is None:
        return
    with tenant_context(tenant):
        with transaction.atomic():
            job: Dispatch | None = (
                Dispatch.objects.select_for_update(of=("self",))
                .select_related("channel__tenant")
                .filter(pk=job_id, due__lte=timezone.now())
                .first()
            )
            if job is None:
                return
            c = active(job.channel)
            if not c or job.attempts >= 12:
                if job.state != "accepted":
                    job.state = "unknown" if job.attempts else "revoked"
                job.due = None
                job.save()
                clear_code(job)
                return
            job.attempts += 1
            job.due = timezone.now() + timedelta(seconds=60)
            job.save()
        # Nenhuma trava ou transação aberta durante I/O.
        try:
            code, data = exchange(c, job)
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            code, data = 503, {}
        with transaction.atomic():
            current: Dispatch = Dispatch.objects.select_for_update().get(pk=job.pk)
            if current.attempts != job.attempts or current.due != job.due:
                return
            if code in (200, 202):
                try:
                    if data.get("key") != str(job.key):
                        raise ValueError
                    apply_status(current, UUID(str(data.get("message_id"))), str(data.get("state")))
                    return
                except ValueError:
                    code = 503
            if code in (400, 409, 410, 422) and current.state == "pending":
                current.state = "expired" if code == 410 else "failed" if code != 409 else "unknown"
                current.due = None
            elif current.attempts >= 12:
                if current.state != "accepted":
                    current.state = "unknown"
                current.due = None
            else:
                current.due = timezone.now() + timedelta(seconds=min(2**job.attempts, 300))
            current.save()
            if not current.due:
                clear_code(current)


@shared_task(name="messaging.maintenance")
def maintenance() -> None:
    now = timezone.now()
    # Limpeza inclusive para barbearias desativadas. Sem leitura do conteúdo.
    AccessCode.all_tenants.filter(closed_at=None, expires_at__lte=now).update(
        envelope="", verifier="", closed_at=now
    )
    # O identificador do IP serve apenas à janela de limitação.
    AccessCode.all_tenants.filter(created_at__lte=now - timedelta(minutes=15)).exclude(
        ip_hash=""
    ).update(ip_hash="")
    if settings.REMINDER_HOURS:
        for channel in Channel.all_tenants.filter(
            revoked_at=None, tenant__is_active=True
        ).select_related("tenant"):
            with tenant_context(channel.tenant):
                reminders.schedule(now)


def publish_chat(tenant_id: int, chat_id: int) -> None:
    process_chat.apply_async(args=(tenant_id, chat_id), retry=False, expires=60)


@shared_task(name="agent.process")
def process_chat(tenant_id: int, chat_id: int) -> None:
    from .agent.engine import run

    run(tenant_id, chat_id)


@shared_task(name="agent.sweep")
def sweep_chats() -> None:
    from django.db.models import F, Min

    from .models import Turn

    for item in (
        Turn.all_tenants.filter(due__isnull=False)
        .values("tenant_id", "conversation_id")
        .annotate(first=Min("pk"))
        .order_by("first")
        .filter(first__in=Turn.all_tenants.filter(due__lte=timezone.now()).values("pk"))[:100]
    ):
        publish_chat(item["tenant_id"], item["conversation_id"])
    # Uma falha final também exige atenção quando o cliente não escreve de novo.
    for tenant_id, chat_id in (
        Dispatch.all_tenants.filter(
            purpose="agent_reply",
            state__in=("unknown", "failed", "expired", "revoked"),
            turn__conversation__paused="",
            turn__revision=F("turn__conversation__revision"),
        )
        .values_list("tenant_id", "turn__conversation_id")
        .distinct()[:100]
    ):
        publish_chat(tenant_id, chat_id)

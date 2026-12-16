"""Validação somente leitura. A saída nunca contém identificadores brutos."""

import hmac
import json
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.http.request import validate_host
from django.utils import timezone

from accounts.models import Role, User
from catalog.models import Professional, Service
from config.celery import app
from core.views import check_cache
from messaging.access import cipher, tag
from messaging.channels import Credentials, credentials
from messaging.models import Channel, Conversation, Dispatch, Turn
from messaging.pilot import Window, receipt, window
from scheduling.models import BookingOperation, BookingSource, BookingStatus
from scheduling.selectors import horarios_livres
from scheduling.services import assinatura_operacao
from tenants import require_tenant, tenant_context
from tenants.models import Tenant


def ensure(ok: object, reason: str) -> None:
    if not ok:
        raise CommandError(reason)


def check_queues() -> None:
    # Declaração passiva não cria filas nem envia tarefas.
    with app.connection_for_read(connect_timeout=3) as broker:
        broker.ensure_connection(max_retries=0)
        channel: Any = broker.default_channel
        for name in ("agent", "messaging", "dead"):
            _, pending, workers = channel.queue_declare(queue=name, passive=True)
            ensure(
                not pending and (name == "dead" or workers > 0),
                "Verifique as filas e consumidores.",
            )


def available() -> bool:
    tenant = require_tenant()
    now = timezone.now()
    first = now.astimezone(tenant.tzinfo).date()
    deadline = now + timedelta(hours=tenant.booking_cancel_min_hours, minutes=30)
    for service in Service.objects.filter(is_active=True).prefetch_related("professionals"):
        people = service.professionals.all() or Professional.objects.filter(is_active=True)
        for person in people:
            if not person.is_active:
                continue
            for i in range(min(tenant.booking_horizon_days + 1, 15)):
                slots = horarios_livres(person, service, first + timedelta(days=i), now)
                if sum(slot.inicio > deadline for slot in slots) >= 2:
                    return True
    return False


def preflight(pilot: Window, channel: Channel) -> None:
    ensure(pilot.current(), "Janela fechada.")
    ensure(cipher(), "Chave de acesso ausente ou inválida.")
    ensure(not settings.REMINDER_HOURS, "Desligue lembretes para o ensaio principal.")
    ensure(
        not User.objects.filter(tenant=require_tenant(), phone=pilot.phone)
        .exclude(role=Role.CLIENT, is_active=True)
        .exists(),
        "Número reservado ou inativo.",
    )
    ensure(
        User.objects.filter(
            tenant=require_tenant(), is_active=True, role__in=[Role.OWNER, Role.PROFESSIONAL]
        ).exists(),
        "Sem equipe ativa.",
    )
    ensure(
        not Conversation.objects.filter(channel=channel).exists()
        and not Dispatch.objects.filter(channel=channel).exists(),
        "Use um vínculo novo no piloto.",
    )
    ensure(available(), "Sem duas vagas elegíveis no mesmo dia nos próximos 15 dias.")
    executor = MigrationExecutor(connection)
    ensure(not executor.migration_plan(executor.loader.graph.leaf_nodes()), "Migrações pendentes.")
    check_cache()
    check_queues()


def evidence(pilot: Window, channel: Channel, c: Credentials) -> dict[str, str]:
    first, last = pilot.interval
    turns = list(
        Turn.objects.filter(
            conversation__channel=channel,
            conversation__sender=pilot.phone,
            created_at__gte=first,
            created_at__lt=last,
        )
        .select_related("booking", "dispatch")
        .order_by("pk")
    )
    writes = [t for t in turns if t.booking_id]
    ensure([t.tool for t in writes] == ["create", "move"], "Esperava uma criação e uma remarcação.")
    create, move = writes
    old, new = create.booking, move.booking
    if not old or not new:
        raise CommandError("Reservas ausentes.")
    ensure(
        old.rescheduled_to_id == new.pk
        and old.slot != new.slot
        and new.rescheduled_to_id is None
        and all(
            b.source == BookingSource.WHATSAPP
            and b.status == BookingStatus.CANCELLED
            and b.customer_id == old.customer_id
            and pilot.contains(b.created_at)
            for b in (old, new)
        )
        and create.actor_id == move.actor_id == new.customer_id
        and new.customer.phone == pilot.phone,
        "Cadeia, origem, titular ou cancelamento divergente.",
    )
    ensure(
        Dispatch.objects.filter(channel=channel).count() == 6,
        "O ensaio exige seis envios no vínculo dedicado.",
    )
    selected: dict[str, Dispatch] = {}
    for t in turns:
        if t.tool in ("slots", "propose_create", "create", "propose_move", "move"):
            if t.tool in selected:
                raise CommandError("Etapas repetidas. Confira a conversa.")
            selected[t.tool] = t.dispatch
    ensure(
        list(selected) == ["slots", "propose_create", "create", "propose_move", "move"],
        "Confira a consulta e a sequência das propostas.",
    )
    codes = Dispatch.objects.filter(
        channel=channel,
        purpose="login_code",
        access__purpose="customer_login",
        access__customer_id=new.customer_id,
        access__phone_hash=tag(pilot.phone),
        access__created_at__gte=new.created_at,
        access__consumed_at__lt=last,
        access__consumed_at__isnull=False,
        access__verifier="",
        access__envelope="",
    )
    ensure(codes.count() == 1, "Esperava um acesso verificado após a remarcação.")
    code = codes.get()
    selected["customer_login"] = code
    signature = assinatura_operacao(("customer", new.customer_id, new.pk, "cancel"))
    ensure(
        BookingOperation.objects.filter(
            booking=new,
            fingerprint=signature,
            created_at__gte=code.access.consumed_at,
            created_at__lt=last,
        ).count()
        == 1,
        "Falta o cancelamento pelo titular após o acesso.",
    )
    ensure(
        all(
            d.channel_id == channel.pk
            and d.state == "delivered"
            and d.message_id
            and pilot.contains(d.created_at)
            for d in selected.values()
        ),
        "Faltam recibos de entrega.",
    )
    return {k: receipt(c, str(d.key), str(d.message_id)) for k, d in selected.items()}


def report(rehearsal: bool, stage: str) -> dict[str, Any]:
    pilot = window()
    if pilot is None:
        raise CommandError("Configure a janela e o número do piloto.")
    configs = credentials()
    ensure(len(configs) == 1, "O piloto exige exatamente uma conexão.")
    c = next(iter(configs.values()))
    ensure(
        settings.AGENT_TENANTS == [c.tenant], "O piloto exige uma única barbearia ativa no agente."
    )
    url = urlsplit(settings.MESSAGING_URL)
    if rehearsal:
        ensure(
            url.scheme == "http" and url.hostname == "127.0.0.1", "Ensaio exige simulador local."
        )
    else:
        ensure(
            url.scheme == "https"
            and not settings.DEBUG
            and settings.CUSTOMER_VERIFICATION_REQUIRED
            and settings.SESSION_COOKIE_SECURE
            and settings.CSRF_COOKIE_SECURE
            and settings.SECURE_SSL_REDIRECT
            and "localhost" in settings.ALLOWED_HOSTS
            and settings.TENANT_BASE_DOMAINS
            and settings.TENANT_BASE_DOMAINS[0]
            not in ("localhost", "127.0.0.1", "exemplo-hml.com.br")
            and "*" not in settings.ALLOWED_HOSTS
            and validate_host(
                f"{c.tenant}.{settings.TENANT_BASE_DOMAINS[0].lstrip('.')}", settings.ALLOWED_HOSTS
            )
            and len(settings.SECRET_KEY) >= 50,
            "Confira HTTPS, domínio, cookies e verificação obrigatória.",
        )
    tenant = Tenant.objects.get(slug=c.tenant, is_active=True)
    result: dict[str, Any] = dict(
        mode="rehearsal" if rehearsal else "pilot", stage=stage, scope=pilot.scope(c)
    )
    with tenant_context(tenant):
        channel = Channel.objects.get(revoked_at=None)
        ensure(c.matches(channel), "Conexão não sincronizada.")
        ensure(
            not Turn.objects.filter(due__isnull=False).exists()
            and not Dispatch.objects.filter(
                channel=channel, state__in=["unknown", "sending", "queued", "pending", "accepted"]
            ).exists(),
            "Confira turnos, envios pendentes e recibos.",
        )
        if stage == "preflight":
            preflight(pilot, channel)
        else:
            result["receipts"] = evidence(pilot, channel, c)
    canonical = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
    result["signature"] = hmac.digest(
        c.webhook_secret.encode(), b"pilot-report-v1|" + canonical, "sha256"
    ).hex()
    return result


class Command(BaseCommand):
    help = "Confere o piloto sem disparar mensagens e emite somente referências pseudonimizadas."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("stage", choices=["preflight", "evidence"])
        parser.add_argument("--rehearsal", action="store_true")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            output = report(options["rehearsal"], options["stage"])
        except CommandError:
            raise
        except Exception:
            raise CommandError(
                "Verifique configuração, dados, migrações e dependências do piloto."
            ) from None
        self.stdout.write(json.dumps(output))

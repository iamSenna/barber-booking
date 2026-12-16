import hashlib
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from messaging.channels import credentials
from messaging.models import AccessCode, Channel, Dispatch
from tenants import tenant_context
from tenants.models import Tenant


class Command(BaseCommand):
    help = "Aplica a lista completa de canais e revoga vínculos ausentes."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--actor", required=True)
        parser.add_argument("--allow-empty", action="store_true")

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        wanted = credentials()
        actor = options["actor"].strip()
        if not actor or len(actor) > 100 or (not wanted and not options["allow_empty"]):
            raise CommandError("Informe o responsável e confirme lista vazia com --allow-empty.")
        # Comando de plataforma. Travar em ordem fixa inclusive no primeiro cadastro.
        tenants = {t.slug: t for t in Tenant.objects.select_for_update().order_by("pk")}
        for channel in Channel.all_tenants.select_for_update().filter(revoked_at=None):
            c = wanted.get(str(channel.connection_id))
            if c and c.matches(channel):
                del wanted[c.connection_id]
                continue
            with tenant_context(channel.tenant):
                channel.revoked_at = timezone.now()
                channel.revoked_by = actor
                channel.save()
                AccessCode.objects.filter(closed_at=None).update(
                    envelope="", verifier="", closed_at=timezone.now()
                )
                Dispatch.objects.filter(channel=channel, due__isnull=False, attempts=0).update(
                    state="revoked", due=None
                )
                Dispatch.objects.filter(channel=channel, state="accepted").update(due=None)
                Dispatch.objects.filter(channel=channel, due__isnull=False).update(
                    state="unknown", due=None
                )
        for c in wanted.values():
            tenant = tenants.get(c.tenant)
            if (
                not tenant
                or not tenant.is_active
                or Channel.all_tenants.filter(
                    connection_id=c.connection_id, generation__gte=c.generation
                ).exists()
            ):
                raise CommandError("Barbearia inativa, inexistente ou geração obsoleta.")
            hashes = [
                hashlib.sha256(value.encode()).hexdigest() for value in (c.token, c.webhook_secret)
            ]
            if Channel.all_tenants.filter(
                Q(token_hash__in=hashes) | Q(webhook_hash__in=hashes)
            ).exists():
                raise CommandError("Use novas credenciais para a nova geração.")
            with tenant_context(tenant):
                Channel.objects.create(
                    connection_id=c.connection_id,
                    generation=c.generation,
                    project=c.project,
                    fingerprint=c.fingerprint(),
                    activated_by=actor,
                    token_hash=hashes[0],
                    webhook_hash=hashes[1],
                )

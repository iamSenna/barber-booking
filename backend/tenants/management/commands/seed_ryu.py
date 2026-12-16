"""Dados sintéticos da primeira validação. Não sincroniza canais nem envia mensagens."""

import sys
from datetime import time
from getpass import getpass
from typing import Any

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import IntegrityError, transaction

from accounts.models import Role, User, validate_e164
from catalog.models import Professional, Service
from scheduling.models import Availability
from tenants import tenant_context
from tenants.models import Tenant


def login(stdin: bool) -> tuple[str, str]:
    if stdin:
        if sys.stdin.isatty():
            raise CommandError("Use --stdin apenas com entrada redirecionada.")
        phone, password = sys.stdin.readline().strip(), sys.stdin.readline().rstrip("\r\n")
    else:
        if not sys.stdin.isatty():
            raise CommandError("Use um terminal ou --stdin.")
        phone = getpass("Telefone do dono em E.164 (oculto) ").strip()
        password = getpass("Senha do dono ")
        if getpass("Repita a senha ") != password:
            raise CommandError("As senhas divergem.")
    if not password.strip() or phone == settings.PILOT_PHONE:
        raise CommandError("Use credenciais próprias do dono, distintas das do participante.")
    validate_e164(phone)
    validate_password(password, User(phone=phone, name="Guile"))
    return phone, password


@transaction.atomic
def seed(phone: str, password: str) -> bool:
    if Tenant.objects.exclude(slug="ryu").exists():
        raise CommandError("Use uma base isolada para o ensaio.")
    tenant = Tenant.objects.select_for_update().filter(slug="ryu").first()
    if tenant:
        with tenant_context(tenant):
            owner = tenant.users.filter(phone=phone, role=Role.OWNER, is_active=True).first()
            if (
                not tenant.is_active
                or not owner
                or not check_password(password, owner.password)
                or not Professional.objects.filter(
                    user=owner, is_active=True, availabilities__isnull=False
                ).exists()
                or not Service.objects.filter(name="Corte", is_active=True).exists()
            ):
                raise CommandError("Cadastro existente incompatível. Nenhum dado alterado.")
        return False

    tenant = Tenant.objects.create(slug="ryu", name="Barbearia do Ryu")
    with tenant_context(tenant):
        owner = User.objects.create_user(
            phone, password, tenant=tenant, name="Guile", role=Role.OWNER
        )
        professional = Professional.objects.create(display_name="Guile", user=owner)
        Service.objects.create(name="Corte", duration_minutes=30, price="40.00")
        for weekday in range(6):
            Availability.objects.create(
                professional=professional, weekday=weekday, start=time(9), end=time(18)
            )
    return True


class Command(BaseCommand):
    help = "Prepara a barbearia de teste ryu em base isolada, sem sobrescrever contas."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--stdin", action="store_true", help="Telefone e senha, uma linha cada."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            created = seed(*login(options["stdin"]))
        except (ValidationError, IntegrityError):
            raise CommandError(
                "Confira telefone, política de senha e dados da barbearia."
            ) from None
        self.stdout.write("ryu criada." if created else "ryu já configurada. Sem alterações.")

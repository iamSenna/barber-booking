"""Desafios de acesso de uso único. A fila recebe só a referência do pedido."""

import secrets
from datetime import timedelta
from uuid import UUID, uuid4

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.debug import sensitive_variables
from rest_framework.exceptions import Throttled

from accounts.models import Role, User
from messaging.pilot import permits
from tenants import require_tenant

from .channels import active
from .models import AccessCode, Channel, Consent, Dispatch


def required() -> bool:
    # Na demonstração local sem canal, preservar o agendamento manual.
    return bool(
        settings.CUSTOMER_VERIFICATION_REQUIRED
        or settings.CUSTOMER_CODE_KEY
        or Channel.objects.exists()
    )


def tag(value: str, scope: str = "phone") -> str:
    return salted_hmac(
        f"customer.{scope}", f"{require_tenant().pk}:{value}", algorithm="sha256"
    ).hexdigest()


def cipher() -> Fernet | None:
    if not settings.CUSTOMER_CODE_KEY or settings.CUSTOMER_CODE_KEY == settings.SECRET_KEY:
        return None
    try:
        return Fernet(settings.CUSTOMER_CODE_KEY.encode())
    except ValueError:
        return None


def close(code: AccessCode, *, consumed: bool = False) -> None:
    code.closed_at = timezone.now()
    code.consumed_at = code.closed_at if consumed else None
    code.verifier = ""
    code.envelope = ""
    code.save()
    Dispatch.objects.filter(access=code, attempts=0).update(due=None, state="expired")


@sensitive_variables()
def verification_tag(challenge: UUID, digits: str, customer: User | None) -> str:
    revision = customer.auth_revision if customer else 0
    suffix = f":{revision}" if revision else ""
    return tag(f"{challenge}:{digits}{suffix}", "verify")


@sensitive_variables()
@transaction.atomic
def issue(phone: str, ip: str, purpose: str) -> UUID | None:
    from .tasks import publish

    if not permits(phone):
        return uuid4()
    box = cipher()
    channel = Channel.objects.select_for_update().filter(revoked_at=None).first()
    if not channel or not active(channel) or not box:
        return None
    now = timezone.now()
    phone_hash = tag(phone)
    ip_hash = tag(ip, "ip")
    # A trava do canal serializa os limites inclusive com o Redis indisponível.
    recent = AccessCode.objects.filter(created_at__gt=now - timedelta(minutes=15))
    number = recent.filter(phone_hash=phone_hash)
    if number.filter(created_at__gt=now - timedelta(seconds=60)).exists():
        raise Throttled(wait=60, detail="Aguarde um minuto para pedir outro código.")
    if number.count() >= 3 or recent.filter(ip_hash=ip_hash).count() >= 15 or recent.count() >= 120:
        raise Throttled(wait=900, detail="Limite de códigos atingido. Tente novamente mais tarde.")
    previous = (
        AccessCode.objects.select_for_update().filter(phone_hash=phone_hash, closed_at=None).first()
    )
    if previous:
        close(previous)
    customer = User.objects.filter(
        tenant=require_tenant(), role=Role.CLIENT, is_active=True, phone=phone
    ).first()
    # O mesmo fluxo e resposta para números desconhecidos e contas de equipe.
    challenge = uuid4()
    digits = f"{secrets.randbelow(1_000_000):06d}"
    verifier = verification_tag(challenge, digits, customer)
    expires = now + timedelta(minutes=5)
    access = AccessCode.objects.create(
        challenge=challenge,
        purpose=purpose,
        phone_hash=phone_hash,
        ip_hash=ip_hash,
        customer_id=customer.pk if customer else None,
        verifier=verifier,
        envelope=box.encrypt(f"{phone}:{digits}".encode()).decode(),
        expires_at=expires,
    )
    job = Dispatch.objects.create(
        channel=channel,
        access=access,
        purpose="login_code",
        key=uuid4(),
        fingerprint=phone_hash,
        requested_by=customer.pk if customer else 0,
        expires_at=expires,
    )
    transaction.on_commit(lambda: publish(job.tenant_id, job.pk), robust=True)
    return challenge


def customer_for(code: AccessCode, *, lock: bool = False) -> User | None:
    if code.closed_at or code.expires_at <= timezone.now() or not code.customer_id:
        return None
    customers = User.objects.filter(
        tenant=require_tenant(), pk=code.customer_id, is_active=True, role=Role.CLIENT
    )
    if lock:
        customers = customers.select_for_update(no_key=True)
    customer = customers.first()
    if customer and tag(customer.phone) == code.phone_hash:
        return customer
    return None


@sensitive_variables()
def login_message(access_id: int) -> tuple[str, str] | None:
    code: AccessCode = AccessCode.objects.get(pk=access_id)
    customer = customer_for(code)
    box = cipher()
    if not box or not code.envelope or code.closed_at or code.expires_at <= timezone.now():
        return None
    try:
        phone, digits = box.decrypt(code.envelope.encode()).decode().split(":")
    except InvalidToken:
        return None
    if tag(phone) != code.phone_hash or not (customer or can_register(code, phone)):
        return None
    if not secrets.compare_digest(
        verification_tag(code.challenge, digits, customer), code.verifier
    ):
        return None
    return (
        phone,
        f"Seu código de acesso é {digits}. Ele vence em 5 minutos. Não compartilhe.",
    )


def can_register(code: AccessCode, phone: str) -> bool:
    return (
        code.purpose == "first_booking"
        and code.customer_id is None
        and not User.objects.filter(tenant=require_tenant(), phone=phone).exists()
    )


@sensitive_variables()
@transaction.atomic
def consume(challenge: UUID, digits: str, phone: str, purpose: str, name: str = "") -> User | None:
    channel = Channel.objects.select_for_update().filter(revoked_at=None).first()
    if not permits(phone) or not channel or not active(channel) or not cipher():
        return None
    code: AccessCode | None = (
        AccessCode.objects.select_for_update()
        .filter(challenge=challenge, closed_at=None, purpose=purpose)
        .first()
    )
    if not code:
        return None
    if tag(phone) != code.phone_hash:
        return None
    user = customer_for(code, lock=True)
    # A espera pelas travas pode ter atravessado um dos prazos.
    if code.expires_at <= timezone.now() or not permits(phone):
        close(code)
        return None
    sent = Dispatch.objects.filter(
        access=code,
        channel=channel,
        attempts__gt=0,
        message_id__isnull=False,
        state__in=("accepted", "delivered", "unknown"),
    ).exists()
    if not sent or (not user and not can_register(code, phone)):
        return None
    if not secrets.compare_digest(verification_tag(challenge, digits, user), code.verifier):
        code.attempts += 1
        if code.attempts >= 5:
            close(code)
        else:
            code.save(update_fields=["attempts"])
        return None
    if user is None:
        user = User.objects.create_user(
            phone, None, tenant=require_tenant(), name=name, role=Role.CLIENT
        )
        code.customer_id = user.pk
    elif purpose == "first_booking" and name and not user.name:
        # O WhatsApp pode ter criado a conta apenas com o número.
        User.objects.filter(
            tenant=require_tenant(),
            pk=user.pk,
            phone=phone,
            role=Role.CLIENT,
            is_active=True,
            name="",
        ).update(name=name)
        user.refresh_from_db(fields=["name"])
    Consent.objects.create(
        customer_id=user.pk,
        phone_hash=code.phone_hash,
        purpose="login_code",
        origin=purpose,
        enabled=True,
        version=code.policy_version,
    )
    close(code, consumed=True)
    return user

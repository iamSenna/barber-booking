from datetime import datetime, timedelta
from functools import partial
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from accounts.models import Role, User
from scheduling.models import Booking, BookingStatus
from tenants import require_tenant

from .access import tag
from .channels import active
from .models import Channel, Consent, Dispatch


def preference(user: User) -> Consent | None:
    latest: Consent | None = (
        Consent.objects.filter(customer_id=user.pk, purpose="reminder").order_by("-pk").first()
    )
    if latest and latest.phone_hash == tag(user.phone) and latest.version == 1:
        return latest
    return None


@transaction.atomic
def choose(user: User, enabled: bool) -> None:
    current = User.objects.select_for_update().get(tenant=require_tenant(), pk=user.pk)
    if current.phone != user.phone or current.role != Role.CLIENT or not current.is_active:
        raise ValueError
    previous = preference(current)
    if previous and previous.enabled == enabled:
        return
    Consent.objects.create(customer_id=user.pk, phone_hash=tag(user.phone), enabled=enabled)
    if not enabled:
        Dispatch.objects.filter(
            purpose="reminder", booking__customer_id=user.pk, state="pending", attempts=0
        ).update(state="revoked", due=None)


def due_booking(booking: Booking, now: datetime, hours: int) -> bool:
    target = booking.slot.lower - timedelta(hours=hours)
    return (
        hours > 0
        and hours == settings.REMINDER_HOURS
        and target <= now < target + timedelta(minutes=10)
        and 8 <= target.astimezone(require_tenant().tzinfo).hour < 20
        and 8 <= now.astimezone(require_tenant().tzinfo).hour < 20
        and booking.status == BookingStatus.CONFIRMED
        and booking.customer.is_active
        and booking.customer.role == Role.CLIENT
        and booking.customer.tenant_id == require_tenant().pk
    )


def valid(job: Dispatch, booking: Booking) -> bool:
    if not due_booking(booking, timezone.now(), job.reminder_hours or 0):
        return False
    latest = preference(booking.customer)
    return bool(
        latest
        and latest.enabled
        and latest.pk == job.consent_id
        and job.fingerprint == tag(booking.slot.lower.isoformat(), "slot")
    )


def schedule(now: datetime) -> None:
    from .tasks import publish

    hours = settings.REMINDER_HOURS
    if not 0 < hours <= 168 or not 8 <= now.astimezone(require_tenant().tzinfo).hour < 20:
        return
    channel = Channel.objects.filter(revoked_at=None).first()
    if not channel or not active(channel):
        return
    upper = now + timedelta(hours=hours)
    candidates = Booking.objects.filter(
        status=BookingStatus.CONFIRMED,
        slot__startswith__gt=upper - timedelta(minutes=10),
        slot__startswith__lte=upper,
    ).select_related("customer")
    for booking in candidates:
        choice = preference(booking.customer)
        if not choice or not choice.enabled or not due_booking(booking, now, hours):
            continue
        with transaction.atomic():
            job, created = Dispatch.objects.get_or_create(
                booking=booking,
                reminder_hours=hours,
                purpose="reminder",
                defaults=dict(
                    channel=channel,
                    consent=choice,
                    requested_by=booking.customer_id,
                    fingerprint=tag(booking.slot.lower.isoformat(), "slot"),
                    key=uuid4(),
                    expires_at=booking.slot.lower - timedelta(hours=hours) + timedelta(minutes=10),
                ),
            )
            if created:
                transaction.on_commit(partial(publish, job.tenant_id, job.pk), robust=True)

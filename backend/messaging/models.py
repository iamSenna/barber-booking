from uuid import uuid4

from django.db import models
from django.utils import timezone

from tenants.models import TenantModel


class Channel(TenantModel):
    connection_id = models.UUIDField()
    generation = models.PositiveIntegerField()
    project = models.CharField(max_length=100)
    fingerprint = models.CharField(max_length=64)
    token_hash = models.CharField(max_length=64, unique=True)
    webhook_hash = models.CharField(max_length=64, unique=True)
    activated_at = models.DateTimeField(auto_now_add=True)
    activated_by = models.CharField(max_length=100)
    revoked_at = models.DateTimeField(null=True)
    revoked_by = models.CharField(max_length=100, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["id", "tenant"], name="channel_tenant_pair"),
            models.UniqueConstraint(fields=["connection_id", "generation"], name="channel_version"),
            models.UniqueConstraint(
                fields=["tenant"], condition=models.Q(revoked_at=None), name="channel_active_tenant"
            ),
            models.UniqueConstraint(
                fields=["connection_id"],
                condition=models.Q(revoked_at=None),
                name="channel_active_connection",
            ),
            models.CheckConstraint(
                condition=models.Q(generation__gt=0), name="generation_positive"
            ),
        ]


class Event(TenantModel):
    channel = models.ForeignKey(Channel, on_delete=models.PROTECT)
    event_id = models.UUIDField()
    kind = models.CharField(max_length=16)
    external_id = models.CharField(max_length=200, null=True)  # noqa: DJ001 (recibo sem ID externo)
    sender = models.CharField(max_length=16, blank=True)
    text = models.TextField(blank=True)
    fingerprint = models.CharField(max_length=64)
    occurred_at = models.DateTimeField()
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["channel", "event_id"], name="event_once"),
            models.UniqueConstraint(fields=["channel", "external_id"], name="inbound_once"),
            models.UniqueConstraint(fields=["id", "tenant"], name="event_tenant"),
        ]


class AccessCode(TenantModel):
    """O identificador público é independente da chave interna de transporte."""

    challenge = models.UUIDField(default=uuid4, unique=True)
    customer_id = models.BigIntegerField(null=True)
    phone_hash = models.CharField(max_length=64)
    ip_hash = models.CharField(max_length=64)
    purpose = models.CharField(max_length=32, default="customer_login")
    policy_version = models.PositiveSmallIntegerField(default=1)
    verifier = models.CharField(max_length=64, blank=True)
    envelope = models.TextField(blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    closed_at = models.DateTimeField(null=True)
    consumed_at = models.DateTimeField(null=True)

    class Meta:
        indexes = [models.Index(fields=["tenant", "created_at"])]
        constraints = [
            models.UniqueConstraint(fields=["id", "tenant"], name="access_code_tenant"),
            models.UniqueConstraint(
                fields=["tenant", "phone_hash", "purpose"],
                condition=models.Q(closed_at=None),
                name="one_open_code",
            ),
        ]


class Consent(TenantModel):
    """Cada escolha explícita gera uma nova linha. A última vale para esse número."""

    customer_id = models.BigIntegerField()
    phone_hash = models.CharField(max_length=64)
    purpose = models.CharField(max_length=32, default="reminder")
    enabled = models.BooleanField()
    version = models.PositiveSmallIntegerField(default=1)
    origin = models.CharField(max_length=32, default="customer_portal")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["tenant", "customer_id", "purpose", "id"])]
        constraints = [models.UniqueConstraint(fields=["id", "tenant"], name="consent_tenant")]


class Conversation(TenantModel):
    channel = models.ForeignKey(Channel, on_delete=models.PROTECT)
    sender = models.CharField(max_length=16)
    paused = models.CharField(max_length=32, blank=True)
    assigned_to = models.BigIntegerField(null=True)
    revision = models.PositiveIntegerField(default=1)
    draft = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["channel", "sender"], name="chat_per_sender"),
            models.UniqueConstraint(fields=["id", "tenant"], name="chat_tenant"),
        ]


class Turn(TenantModel):
    conversation = models.ForeignKey(Conversation, on_delete=models.PROTECT)
    event = models.OneToOneField(Event, on_delete=models.PROTECT, null=True)
    revision = models.PositiveIntegerField()
    state = models.CharField(max_length=24, default="pending")
    tool = models.CharField(max_length=32, blank=True)
    actor_id = models.BigIntegerField(null=True)
    booking = models.ForeignKey("scheduling.Booking", on_delete=models.PROTECT, null=True)
    proposal = models.JSONField(default=dict)
    answer = models.TextField(blank=True)
    model = models.CharField(max_length=128, blank=True)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost = models.PositiveBigIntegerField(default=0)
    elapsed_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True)
    due = models.DateTimeField(default=timezone.now, null=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["id", "tenant"], name="turn_tenant"),
        ]
        indexes = [
            models.Index(fields=["tenant", "started_at"]),
            models.Index(fields=["conversation", "id"]),
        ]


class Dispatch(TenantModel):
    channel = models.ForeignKey(Channel, on_delete=models.PROTECT)
    turn = models.OneToOneField(Turn, on_delete=models.PROTECT, null=True)
    purpose = models.CharField(max_length=32, default="booking_link")
    booking = models.ForeignKey("scheduling.Booking", on_delete=models.PROTECT, null=True)
    access = models.OneToOneField(AccessCode, on_delete=models.PROTECT, null=True)
    consent = models.ForeignKey(Consent, on_delete=models.PROTECT, null=True)
    reminder_hours = models.PositiveSmallIntegerField(null=True)
    requested_by = models.BigIntegerField()
    key = models.UUIDField()
    fingerprint = models.CharField(max_length=64)
    message_id = models.UUIDField(null=True)
    state = models.CharField(max_length=16, default="pending")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveIntegerField(default=0)
    due = models.DateTimeField(default=timezone.now, null=True, db_index=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        purpose="agent_reply",
                        turn__isnull=False,
                        booking=None,
                        access=None,
                        consent=None,
                        reminder_hours=None,
                    )
                    | models.Q(
                        turn=None,
                        purpose="booking_link",
                        booking__isnull=False,
                        access=None,
                        consent=None,
                        reminder_hours=None,
                    )
                    | models.Q(
                        turn=None,
                        purpose="login_code",
                        booking=None,
                        access__isnull=False,
                        consent=None,
                        reminder_hours=None,
                    )
                    | models.Q(
                        turn=None,
                        purpose="reminder",
                        booking__isnull=False,
                        access=None,
                        consent__isnull=False,
                        reminder_hours__gt=0,
                        reminder_hours__isnull=False,
                    )
                ),
                name="dispatch_purpose_fields",
            ),
            models.UniqueConstraint(
                fields=["booking", "reminder_hours"],
                condition=models.Q(purpose="reminder"),
                name="one_reminder_window",
            ),
            models.UniqueConstraint(fields=["tenant", "key"], name="dispatch_operation"),
            models.UniqueConstraint(fields=["channel", "message_id"], name="dispatch_message"),
        ]

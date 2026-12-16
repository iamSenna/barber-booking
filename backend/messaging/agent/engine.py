"""Uma entrada durável por evento e uma resposta por turno.

A ordem de travamento é canal, conversa e turno. O canal serializa a reserva do
orçamento da loja. A inferência ocorre fora dessas transações.
"""

import hashlib
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone

from accounts.models import Role, User
from messaging.channels import active
from messaging.models import Channel, Conversation, Dispatch, Event, Turn
from messaging.pilot import permits
from tenants import require_tenant, tenant_context
from tenants.models import Tenant

from . import model, tools


def change(chat: Conversation, reason: str, actor: int | None = None) -> None:
    chat.revision += 1
    chat.paused = reason
    chat.assigned_to = actor if reason else None
    chat.draft = {}
    chat.save()
    Turn.objects.filter(conversation=chat, due__isnull=False).update(state="stopped", due=None)
    if actor:
        Turn.objects.create(
            conversation=chat,
            revision=chat.revision,
            actor_id=actor,
            state="manual",
            tool="take" if reason else "resume",
            due=None,
        )


def receive(event: Event) -> None:
    from messaging.tasks import publish_chat

    if require_tenant().slug not in settings.AGENT_TENANTS:
        return
    chat, _ = Conversation.objects.get_or_create(channel=event.channel, sender=event.sender)
    chat.save(update_fields=["updated_at"])
    # Eventos assinados têm precisão de um segundo. Na fronteira da retomada,
    # preservar a mensagem no histórico sem lhe atribuir uma ação automática.
    manual = (
        bool(chat.paused)
        or Turn.objects.filter(
            conversation=chat,
            revision=chat.revision,
            tool="resume",
            created_at__gte=event.occurred_at,
        ).exists()
    )
    handoff = not manual and model.control(event.text) == "human"
    if handoff:
        change(chat, "customer")
        manual = True
    Turn.objects.create(
        conversation=chat,
        event=event,
        revision=chat.revision,
        state="manual" if manual else "pending",
        tool="human" if handoff else "",
        due=None if manual else timezone.now(),
    )
    if not manual:
        transaction.on_commit(lambda: publish_chat(chat.tenant_id, chat.pk), robust=True)


def budget(chat: Conversation, maximum: int) -> bool:
    # Uma janela móvel inclui chamadas abandonadas e trocas de conexão.
    recent = Turn.objects.filter(started_at__gt=timezone.now() - timedelta(hours=24))
    for query, turns, limit in (
        (recent, settings.AGENT_SHOP_TURNS, settings.AGENT_SHOP_BUDGET),
        (
            recent.filter(conversation__sender=chat.sender),
            settings.AGENT_CHAT_TURNS,
            settings.AGENT_CHAT_BUDGET,
        ),
    ):
        total = query.aggregate(n=Count("pk"), cost=Sum("cost"))
        if total["n"] >= turns or (total["cost"] or 0) + maximum > limit:
            return False
    return True


def stop(chat: Conversation, t: Turn, reason: str) -> None:
    change(chat, reason)
    t.state = reason
    t.due = None
    t.save()


def locked(pk: int) -> Conversation | None:
    channel = Channel.objects.select_for_update().filter(conversation__pk=pk).first()
    if not channel:
        return None
    chat: Conversation = Conversation.objects.select_for_update().get(pk=pk)
    if chat.paused:
        return None
    if (
        not active(channel)
        or require_tenant().slug not in settings.AGENT_TENANTS
        or not permits(chat.sender)
    ):
        change(chat, "disabled")
        return None
    return chat


def customer(chat: Conversation) -> User | None:
    # Permitir o KEY SHARE da FK da reserva enquanto o site detém a agenda.
    return (
        User.objects.select_for_update(no_key=True)
        .filter(tenant=require_tenant(), phone=chat.sender)
        .first()
    )


@transaction.atomic
def claim(pk: int) -> Turn | None:
    chat = locked(pk)
    if not chat:
        return None
    t: Turn | None = (
        Turn.objects.filter(conversation=chat, due__isnull=False).order_by("pk").first()
    )
    now = timezone.now()
    if not t:
        if Dispatch.objects.filter(
            turn__conversation=chat,
            turn__revision=chat.revision,
            state__in=("unknown", "failed", "expired", "revoked"),
        ).exists():
            change(chat, "delivery")
        return None
    if not t.due or t.due > now or not t.event:
        return None
    if t.state == "running":
        # Não repetir uma inferência possivelmente cobrada.
        stop(chat, t, "interrupted")
        return None
    if (
        not permits(chat.sender, t.event.occurred_at)
        or t.event.channel_id != chat.channel_id
        or t.event.sender != chat.sender
        or t.event.occurred_at < now - timedelta(minutes=10)
        or t.revision != chat.revision
    ):
        stop(chat, t, "stale")
        return None
    previous = (
        Dispatch.objects.filter(turn__conversation=chat, turn__revision=chat.revision)
        .order_by("-pk")
        .first()
    )
    if previous and previous.state not in ("accepted", "delivered"):
        if (
            previous.state in ("pending", "sending", "queued")
            and previous.expires_at > now
            and previous.due
        ):
            t.due = now + timedelta(seconds=2)
            t.save()
        else:
            stop(chat, t, "delivery")
        return None
    user = customer(chat)
    if user and (not user.is_active or user.role != Role.CLIENT):
        stop(chat, t, "identity")
        return None
    t.actor_id = user.pk if user else None
    control = model.control(t.event.text)
    try:
        maximum = 0 if control else model.ceiling()
    except ValueError:
        stop(chat, t, "model_error")
        return None
    if not budget(chat, maximum):
        stop(chat, t, "budget")
        return None
    t.started_at = now
    t.state = "running"
    t.model = "control" if control else settings.AGENT_MODEL
    t.cost = maximum
    t.due = now + timedelta(seconds=45)
    t.save()
    return t


@transaction.atomic
def finish(pk: int, turn_id: int, intent: model.Intent | None) -> None:
    from messaging.tasks import publish

    chat = locked(pk)
    if not chat:
        return
    t = Turn.objects.select_for_update().get(pk=turn_id, conversation=chat)
    if t.state != "running" or not t.started_at or not t.event or t.revision != chat.revision:
        return
    now = timezone.now()
    t.elapsed_ms = max(0, int((now - t.started_at).total_seconds() * 1000))
    if not t.due or t.due <= now:
        stop(chat, t, "interrupted")
        return
    if not intent or intent.action not in (*model.ACTIONS, "decline", "private", "confirm"):
        stop(chat, t, "model_error")
        return
    t.input_tokens, t.output_tokens = intent.inputs, intent.outputs
    t.cost = model.cost(intent)
    if intent.action == "human":
        t.tool = "human"
        stop(chat, t, "customer")
        return
    actor = customer(chat)
    if (
        (actor.pk if actor else None) != t.actor_id
        or actor
        and (actor.role != Role.CLIENT or not actor.is_active)
    ):
        stop(chat, t, "identity")
        return
    t.answer = tools.respond(chat, t, intent, t.event.text, actor)
    chat.save()
    t.state = "done"
    t.due = None
    t.save()
    if t.answer:
        job = Dispatch.objects.create(
            channel=chat.channel,
            turn=t,
            purpose="agent_reply",
            requested_by=t.actor_id or 0,
            key=uuid4(),
            fingerprint=hashlib.sha256(t.answer.encode()).hexdigest(),
            expires_at=now + timedelta(minutes=5),
        )
        transaction.on_commit(lambda: publish(job.tenant_id, job.pk), robust=True)


def run(tenant_id: int, pk: int) -> None:
    tenant = Tenant.objects.filter(pk=tenant_id).first()
    if not tenant:
        return
    with tenant_context(tenant):
        t = claim(pk)
        if not t or not t.event:
            return
        text = t.event.text
        control = model.control(text)
        intent: model.Intent | None
        try:
            if control:
                intent = model.Intent(control)
            else:
                intent = model.predict(text, t.event.occurred_at.astimezone(tenant.tzinfo).date())
                if intent.action not in model.ACTIONS:
                    intent = None
        except Exception:
            # Não registrar corpos, cabeçalhos ou mensagens de erro do provedor.
            intent = None
        finish(pk, t.pk, intent)


def reply(job: Dispatch) -> tuple[str, str] | None:
    t = Turn.objects.select_related("conversation", "event").get(pk=job.turn_id)
    chat = t.conversation
    if (
        require_tenant().slug not in settings.AGENT_TENANTS
        or chat.paused
        or t.revision != chat.revision
        or chat.channel_id != job.channel_id
        or not t.event
        or t.event.sender != chat.sender
        or t.event.channel_id != job.channel_id
        or hashlib.sha256(t.answer.encode()).hexdigest() != job.fingerprint
    ):
        return None
    if (
        t.actor_id
        and not User.objects.filter(
            tenant=require_tenant(),
            pk=t.actor_id,
            phone=chat.sender,
            is_active=True,
            role=Role.CLIENT,
        ).exists()
    ):
        return None
    return chat.sender, t.answer

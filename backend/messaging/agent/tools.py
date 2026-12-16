"""Ferramentas executadas com a conversa travada e o tenant do canal autenticado."""

import re
import secrets
from datetime import date, datetime, timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from accounts.models import Role, User
from catalog.models import Professional, Service
from messaging.models import Conversation, Dispatch, Turn
from scheduling import services
from scheduling.exceptions import ReservaAlterada, ReservaRecusada
from scheduling.models import ACTIVE_STATUSES, Booking, BookingSource
from scheduling.selectors import horarios_livres
from tenants import require_tenant

from .model import Intent, fold

HELP = (
    "Posso listar serviços, consultar vagas, marcar, remarcar ou cancelar. "
    "Experimente “marcar corte amanhã às 10h”, “meus horários” ou “falar com o barbeiro”."
)
CHANGED = "Os dados mudaram. Confira seus horários e faça um novo pedido."
INVALID = "Essa confirmação não está válida. Faça um novo pedido."
ACTION = {"create": "Agendar", "move": "Remarcar", "cancel": "Cancelar"}


def money(s: Service) -> str:
    return f"R$ {s.price:.2f}".replace(".", ",")


def reference(b: Booking) -> str:
    # Seis dígitos consecutivos são reservados ao filtro de códigos de acesso.
    return f"#{b.pk}" if b.pk < 100_000 else f"#{b.pk:_}"


def describe(b: Booking) -> str:
    local = b.slot.lower.astimezone(require_tenant().tzinfo)
    return (
        f"{reference(b)} · {b.service_label} com {b.professional_label} "
        f"em {local:%d/%m/%Y às %H:%M}"
    )


def mine(actor: User | None, selected: str = "") -> list[Booking]:
    if not actor:
        return []
    bookings = (
        Booking.objects.filter(
            customer=actor, status__in=ACTIVE_STATUSES, slot__startswith__gte=timezone.now()
        )
        .select_related("professional", "service")
        .order_by("slot")
    )
    if selected:
        if not selected.isascii() or not selected.isdecimal() or len(selected) > 19:
            return []
        if not 0 < int(selected) < 2**63:
            return []
        return list(bookings.filter(pk=int(selected)))
    return list(bookings[:10])


def show(items: list[Booking]) -> str:
    if not items:
        return "Você não tem próximos horários."
    return "Seus próximos horários\n" + "\n".join(describe(b) for b in items)


def options(p: Professional, s: Service, day: date, old: Booking | None = None) -> list[datetime]:
    return [
        slot.inicio.astimezone(require_tenant().tzinfo)
        for slot in horarios_livres(p, s, day, substituir=old)
        if not old or old.slot.lower != slot.inicio
    ]


def alternatives(p: Professional, s: Service, day: date, slots: list[datetime]) -> str:
    if not slots:
        return f"Não há vaga em {day:%d/%m/%Y}. Qual outro dia prefere?"
    hours = ", ".join(x.strftime("%H:%M") for x in slots[:12])
    return f"{s.name} com {p.display_name} em {day:%d/%m/%Y} · {hours}. Qual horário prefere?"


def snapshot(
    p: Professional, s: Service, old: Booking | None, actor: User | None
) -> dict[str, Any]:
    return dict(
        professional=p.pk,
        service=s.pk,
        price=str(s.price),
        duration=s.duration_minutes,
        professional_name=p.display_name,
        service_name=s.name,
        actor=actor.pk if actor else None,
        original=old.pk if old else None,
        origin=describe(old) if old else "",
        zone=require_tenant().timezone,
    )


def confirm(chat: Conversation, t: Turn, text: str, actor: User | None) -> str:
    ref = fold(text).strip("!. ").partition(" ")[2]
    draft = chat.draft
    if ref and ref == draft.get("completed"):
        return ""
    if not draft.get("proposal"):
        return INVALID
    proposed = Turn.objects.get(conversation=chat, pk=draft["proposal"])
    data = proposed.proposal
    if ref != data["ref"]:
        return f"Responda SIM {data['ref'].upper()}. Para desistir, NÃO."
    chat.draft = {}
    if (
        timezone.now() >= datetime.fromisoformat(data["until"])
        or not Dispatch.objects.filter(turn=proposed, state__in=["accepted", "delivered"]).exists()
    ):
        return INVALID
    action = data["action"]
    t.tool = action
    p = Professional.objects.select_for_update().filter(pk=data["professional"]).first()
    s = Service.objects.select_for_update().filter(pk=data["service"]).first()
    old = None
    if data["original"]:
        if not actor:
            return CHANGED
        old = (
            Booking.objects.select_for_update()
            .filter(
                pk=data["original"],
                customer=actor,
                professional=p,
                service=s,
                status__in=ACTIVE_STATUSES,
            )
            .first()
        )
        if not old:
            return CHANGED
    if not p or not s or not snapshot(p, s, old, actor).items() <= data.items():
        return CHANGED
    if action != "cancel" and not (p.is_active and s.is_active):
        return CHANGED
    if (
        action == "move"
        and s.professionals.exists()
        and not s.professionals.filter(pk=p.pk).exists()
    ):
        return CHANGED
    start = datetime.fromisoformat(data["start"])
    try:
        with transaction.atomic():
            if action == "cancel" and old:
                result = services.cancelar_reserva(old, forcar=False)
            elif action == "move" and old:
                result = services.remarcar_reserva(
                    old, start, forcar=False, source=BookingSource.WHATSAPP
                )
            elif action == "create":
                result = services.criar_reserva(
                    professional=p,
                    service=s,
                    inicio=start,
                    phone=chat.sender,
                    source=BookingSource.WHATSAPP,
                ).reserva
            else:
                raise ReservaAlterada()
            if (
                not User.objects.select_for_update()
                .filter(
                    tenant=require_tenant(),
                    pk=result.customer_id,
                    phone=chat.sender,
                    role=Role.CLIENT,
                    is_active=True,
                )
                .exists()
            ):
                raise ReservaAlterada()
    except ReservaRecusada as err:
        if err.code in ("horario_indisponivel", "horario_fora_da_agenda"):
            chat.draft = {
                k: draft[k]
                for k in ("action", "day", "service", "professional", "original", "updated")
            }
            return "Esse horário não está mais disponível. " + alternatives(
                p, s, start.date(), options(p, s, start.date(), old)
            )
        return str(err)
    t.booking = result
    t.actor_id = result.customer_id
    chat.draft = {"completed": ref}
    status = {"create": "Agendado", "move": "Remarcado", "cancel": "Cancelado"}[action]
    return f"{status}! {describe(result)}"


def named(text: str, names: list[str]) -> set[str]:
    """Descarte nomes embutidos em outro, mas preserve menções independentes."""
    msg = fold(text)
    spans = [
        (match.start(), match.end(), name)
        for name in names
        for match in re.finditer(r"(?<!\w)" + re.escape(fold(name)) + r"(?!\w)", msg)
    ]
    matches = set()
    previous_start = end = -1
    for start, stop, name in sorted(spans, key=lambda span: (span[0], -span[1])):
        if stop > end or (stop == end and start == previous_start):
            matches.add(name)
            previous_start = start
            end = stop
    return matches


def respond(chat: Conversation, t: Turn, intent: Intent, text: str, actor: User | None) -> str:
    now = timezone.now()
    action = intent.action
    t.tool = action
    if action == "confirm":
        return confirm(chat, t, text, actor)
    prev = chat.draft
    chat.draft = {}
    if action == "decline":
        return "Tudo bem, descartei o pedido. A agenda continua como estava."
    if action == "private":
        return "Não envie códigos, links ou telefones aqui. " + HELP
    if action == "help":
        return HELP
    if action == "mine":
        return show(mine(actor))
    menu = list(
        Service.objects.filter(is_active=True).prefetch_related("professionals").order_by("name")
    )
    if action == "services":
        return (
            "Serviços\n"
            + "\n".join(f"{s.name} · {money(s)} · {s.duration_minutes} min" for s in menu[:15])
            if menu
            else "Não há serviços disponíveis."
        )
    if not prev.get("updated") or now > datetime.fromisoformat(prev["updated"]) + timedelta(
        minutes=15
    ):
        prev = {}
    if action == "continue":
        action = prev.get("action", "create" if intent.hour else "slots")
    if action == "slots" and prev.get("action") == "move":
        action = "move"
    if prev.get("action") != action and not (prev.get("action") == "slots" and action == "create"):
        prev = {}
    day = intent.day or prev.get("day", "")
    hour = intent.hour or prev.get("hour", "")
    old = None
    if action in ("cancel", "move"):
        ids = re.findall(r"#([0-9]{1,3}(?:_[0-9]{3})+|[0-9]+)(?!\w)", text)
        selected = ids[0].replace("_", "") if len(ids) == 1 else str(prev.get("original") or "")
        items = mine(actor, selected)
        if not selected and len(items) == 1:
            selected = str(items[0].pk)
        old = next((b for b in items if str(b.pk) == selected), None)
        if not old or len(ids) > 1 or text.count("#") != len(ids):
            items = mine(actor)
            chat.draft = dict(action=action, updated=now.isoformat(), day=day, hour=hour)
            return show(items) + ("\nQual reserva? Responda com # e o número." if items else "")
        service = old.service
        prof = old.professional
    else:
        if not menu:
            return "Não há serviços disponíveis. Você pode pedir para falar com o barbeiro."
        services_named = named(text, [s.name for s in menu])
        candidates = [s for s in menu if s.name in services_named]
        if not candidates and prev.get("service"):
            candidates = [s for s in menu if s.pk == prev["service"]]
        if not candidates and len(menu) == 1:
            candidates = menu
        if len(candidates) != 1:
            chat.draft = dict(action=action, day=day, hour=hour, updated=now.isoformat())
            return "Qual serviço deseja? " + ", ".join(s.name for s in menu[:15])
        service = candidates[0]
        staff = Professional.objects.filter(is_active=True)
        if service.professionals.exists():
            staff = service.professionals.filter(is_active=True)
        people = list(staff)
        if not people:
            return "Não há profissional disponível para esse serviço."
        professionals_named = named(text, [p.display_name for p in people])
        matches = [p for p in people if p.display_name in professionals_named]
        if not matches and prev.get("professional"):
            matches = [p for p in people if p.pk == prev["professional"]]
        if not matches and len(people) == 1:
            matches = people
        if len(matches) != 1:
            chat.draft = dict(
                action=action, day=day, hour=hour, service=service.pk, updated=now.isoformat()
            )
            return "Com quem deseja marcar? " + ", ".join(p.display_name for p in people[:15])
        prof = matches[0]
    chat.draft = dict(
        action=action,
        day=day,
        service=service.pk,
        professional=prof.pk,
        original=old.pk if old else None,
        updated=now.isoformat(),
    )
    if action == "cancel" and old:
        start = old.slot.lower.astimezone(require_tenant().tzinfo)
    else:
        if old and (
            not prof.is_active
            or not service.is_active
            or (
                service.professionals.exists()
                and not service.professionals.filter(pk=prof.pk).exists()
            )
        ):
            return "Essa remarcação precisa da equipe. Peça para falar com o barbeiro."
        if not day:
            chat.draft["hour"] = hour
            return (
                f"Qual dia para {service.name} com {prof.display_name}? Pode dizer amanhã ou DD/MM."
            )
        date_wanted = date.fromisoformat(day)
        slots = options(prof, service, date_wanted, old)
        choices = [slot for slot in slots if slot.strftime("%H:%M") == hour]
        if len(choices) != 1:
            t.tool = "slots"
            return ("Horário indisponível. " if hour else "") + alternatives(
                prof, service, date_wanted, slots
            )
        start = choices[0]
        if action == "slots":
            action = "create"
    # Começar por letra distingue uma proposta do código numérico do portal.
    while True:
        ref = secrets.choice("abcdef") + secrets.token_hex(3)[1:]
        if not Turn.objects.filter(conversation=chat, proposal__ref=ref).exists():
            break
    chat.draft.update(action=action, proposal=t.pk)
    t.proposal = dict(
        snapshot(prof, service, old, actor),
        action=action,
        ref=ref,
        start=start.isoformat(),
        until=(now + timedelta(minutes=5)).isoformat(),
    )
    t.tool = "propose_" + action
    origin = f"De {describe(old)}\nPara " if action == "move" and old else ""
    target = f" {reference(old)}" if action == "cancel" and old else ""
    return (
        f"{ACTION[action]}{target} · {service.name} com {prof.display_name} · {money(service)}\n"
        f"{origin}{start:%d/%m/%Y às %H:%M} ({require_tenant().timezone})\n"
        f"Confirma? Responda SIM {ref.upper()} em até 5 minutos ou NÃO."
    )

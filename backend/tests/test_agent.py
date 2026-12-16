"""Avaliações da conversa com relógio fixo, canal assinado e agenda real."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from django.conf import settings
from django.db import connections
from django.utils import timezone

from accounts.models import User
from catalog.models import Professional, Service
from messaging import tasks
from messaging.agent import engine, model
from messaging.models import Conversation, Dispatch, Turn
from scheduling.models import Booking
from tenants import tenant_context
from tenants.models import Tenant
from tests.support import RYU, Api
from tests.test_booking_api import TELEFONE
from tests.test_messaging import incoming, post

pytest_plugins = ["tests.test_messaging"]
# Domingo às 23h58 em São Paulo.
NOW = datetime(2027, 1, 4, 2, 58, tzinfo=UTC)
ASK = "Quero marcar corte com Guile amanhã às 9h"
PATH = "/api/v1/conversations"


class Chat:
    def __init__(self, c: dict[str, Any]):
        self.c = c
        self.now = NOW

    def receive(self, text: str, phone: str = TELEFONE) -> Conversation:
        data = incoming(
            self.c,
            sender=phone,
            external_id=str(uuid4()),
            text=text,
            timestamp=int(self.now.timestamp()),
        )
        for _ in range(2):
            assert post(self.c, data) == 200
        chat: Conversation = Conversation.all_tenants.get(
            channel__connection_id=self.c["connection_id"], sender=phone
        )
        return chat

    def say(self, text: str, phone: str = TELEFONE) -> Turn:
        chat = self.receive(text, phone)
        engine.run(chat.tenant_id, chat.pk)
        t: Turn = Turn.all_tenants.filter(conversation=chat).latest("pk")
        for d in Dispatch.all_tenants.filter(turn=t):
            tasks.deliver.run(chat.tenant_id, d.pk)
        return t


@pytest.fixture
def bot(
    channels: list[dict[str, Any]],
    guile: Professional,
    corte: Service,
    monkeypatch: pytest.MonkeyPatch,
) -> Chat:
    bot = Chat(channels[0])
    # Uma estação com o conector configurado também precisa testar sem chamadas externas.
    monkeypatch.setattr(settings, "AGENT_MODEL", "local-pt")
    monkeypatch.setattr(settings, "AGENT_API_KEY", "")
    monkeypatch.setattr(settings, "AGENT_CHAT_TURNS", 30)
    monkeypatch.setattr(settings, "AGENT_SHOP_TURNS", 1000)
    monkeypatch.setattr(settings, "AGENT_TENANTS", ["ryu", "ken"])
    monkeypatch.setattr(timezone, "now", lambda: bot.now)
    monkeypatch.setattr("messaging.webhook.time.time", lambda: bot.now.timestamp())
    monkeypatch.setattr(tasks, "publish_chat", Mock())
    monkeypatch.setattr(tasks, "publish", Mock())

    def accepted(c: Any, path: str, data: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return 202, dict(key=data["key"], state="accepted", message_id=str(uuid4()))

    monkeypatch.setattr(tasks, "request", Mock(side_effect=accepted))
    return bot


def yes(t: Turn) -> str:
    return "SIM " + str(t.proposal["ref"]).upper()


def test_journey(bot: Chat) -> None:
    assert "35,00" in bot.say("serviços").answer
    assert "Qual dia" in bot.say("quero marcar").answer
    options = bot.say("amanhã")
    assert options.tool == "slots" and "04/01/2027" in options.answer and "09:00" in options.answer
    proposal = bot.say("9h")
    assert all(
        x in proposal.answer
        for x in ("04/01/2027", "09:00", "Guile", "Corte", "35,00", yes(proposal))
    )
    assert not Booking.all_tenants.exists()
    created = bot.say(yes(proposal))
    assert created.booking and created.booking.source == "whatsapp"
    assert (
        created.booking.customer.phone == TELEFONE
        and created.actor_id == created.booking.customer_id
    )
    assert not bot.say(yes(proposal)).answer
    assert Turn.all_tenants.filter(booking__isnull=False).count() == 1
    assert Dispatch.all_tenants.count() == 5
    assert "09:00" in bot.say("meus horários").answer
    move = bot.say("remarcar para amanhã 10h")
    assert "09:00" in move.answer and "10:00" in move.answer
    moved = bot.say(yes(move))
    assert moved.booking and moved.booking.source == "whatsapp"
    created.booking.refresh_from_db()
    assert created.booking.rescheduled_to_id == moved.booking_id
    cancel = bot.say("cancelar")
    assert "Cancelar" in cancel.answer
    assert bot.say(yes(cancel)).booking_id == moved.booking_id
    assert "não tem" in bot.say("meus horários").answer
    assert not Booking.all_tenants.filter(status="confirmed").exists()
    assert Dispatch.all_tenants.exclude(state="accepted").count() == 0


@pytest.mark.parametrize(
    "change", ["decline", "timeout", "new", "price", "disable", "revoked", "no_ref"]
)
def test_fresh_proposal(
    bot: Chat, change: str, corte: Service, ryu: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    from messaging.models import Channel

    proposal = bot.say(ASK)
    ref = yes(proposal)
    if change == "decline":
        bot.say("não")
    if change == "timeout":
        bot.now += timedelta(minutes=5)
    if change == "new":
        updated = bot.say("prefiro às 10h")
        assert yes(updated) != ref
    if change == "price":
        with tenant_context(ryu):
            Service.objects.filter(pk=corte.pk).update(price="39.00")
    if change == "disable":
        monkeypatch.setattr(settings, "AGENT_TENANTS", [])
        assert post(bot.c, incoming(bot.c, timestamp=int(NOW.timestamp()), text=ref)) == 200
        assert Turn.all_tenants.count() == 1
        return
    if change == "revoked":
        chat = bot.receive(ref)
        Channel.all_tenants.filter(tenant=ryu).update(revoked_at=NOW)
        engine.run(ryu.pk, chat.pk)
        assert not Booking.all_tenants.exists()
        return
    bot.say("sim" if change == "no_ref" else ref)
    assert not Booking.all_tenants.exists()


def test_scope(bot: Chat, channels: list[dict[str, Any]]) -> None:
    proposal = bot.say(ASK)
    original = bot.say(yes(proposal))
    stranger = "+5511988881234"
    assert "Guile" not in bot.say("meus horários", stranger).answer
    assert "Guile" not in Chat(channels[1]).say("meus horários").answer
    assert not bot.say("cancelar #" + str(original.booking_id), stranger).proposal
    assert not bot.say(yes(proposal), stranger).booking_id
    assert bot.say("meus horários", "+5511999990002").state == "identity"
    assert Booking.all_tenants.get().is_active


def test_conflict(bot: Chat, ryu: Tenant, guile: Professional, corte: Service) -> None:
    from scheduling.services import criar_reserva

    first = bot.say(yes(bot.say(ASK)))
    move = bot.say("remarcar amanhã 10h")
    with tenant_context(ryu):
        criar_reserva(
            professional=guile,
            service=corte,
            phone="+5511977771234",
            inicio=datetime(2027, 1, 4, 13, tzinfo=UTC),
        )
    denied = bot.say(yes(move))
    assert "10:30" in denied.answer and not denied.booking_id
    assert Booking.all_tenants.get(pk=first.booking_id).is_active
    assert bot.say("10:30").proposal["action"] == "move"


def test_limits(bot: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "AGENT_CHAT_TURNS", 1)
    monkeypatch.setattr(settings, "AGENT_SHOP_TURNS", 2)
    bot.say(ASK)
    assert bot.say(ASK).state == "budget"
    assert bot.say(ASK, "+5511955551234").proposal
    assert bot.say(ASK, "+5511966661234").state == "budget"
    assert not Booking.all_tenants.exists()


@pytest.mark.parametrize(
    "problem", ["unavailable", "foreign", "excess", "fake_confirm", "truncated", "ok"]
)
def test_model(bot: Chat, monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    for name, value in dict(
        AGENT_MODEL="synthetic",
        AGENT_ENDPOINT="https://model.invalid/v1/chat/completions",
        AGENT_API_KEY="test",
        AGENT_INPUT_RATE=1,
        AGENT_OUTPUT_RATE=2,
        AGENT_CHAT_BUDGET=4400,
        AGENT_SHOP_BUDGET=5000,
    ).items():
        monkeypatch.setattr(settings, name, value)
    connection = Mock()
    monkeypatch.setattr("messaging.agent.model.http.client.HTTPSConnection", connection)
    intent = dict(action="create", day="2027-01-04", hour="09:00")
    if problem == "foreign":
        intent["customer"] = "other"
    if problem == "fake_confirm":
        intent["action"] = "confirm"
    response = connection.return_value.getresponse.return_value
    response.length = 5 if problem == "truncated" else 0
    response.status = 502 if problem == "unavailable" else 200
    response.read.return_value = json.dumps(
        dict(
            choices=[dict(finish_reason="stop", message=dict(content=json.dumps(intent)))],
            usage=dict(prompt_tokens=100, completion_tokens=200 if problem == "excess" else 20),
        )
    ).encode()
    turn = bot.say(ASK)
    assert connection.call_count == 1
    assert TELEFONE not in connection.return_value.request.call_args.args[2]
    assert not Booking.all_tenants.exists()
    if problem == "ok":
        assert turn.proposal and turn.cost == 140 and turn.output_tokens == 20
        assert bot.say("serviços").state == "budget"
    else:
        assert turn.state == "model_error" and turn.cost == model.ceiling()
        bot.say("meus horários")
    assert connection.call_count == 1


@pytest.mark.parametrize(
    "text", ["123456", "meu código é 012345", "https://ryu.localhost/r/abc", "11 99999-3333"]
)
def test_private(bot: Chat, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    mock = Mock()
    monkeypatch.setattr(model, "predict", mock)
    assert bot.say(text).tool == "private"
    mock.assert_not_called()


def test_handoff(bot: Chat, dono_ryu: User, barbeiro_ryu: User, cliente_ryu: User) -> None:
    old = bot.say(ASK)
    assert bot.say("falar com o barbeiro").tool == "human"
    assert bot.say(yes(old)).state == "manual"
    assert Api(RYU, cliente_ryu).get(PATH).status_code == 403
    owner = Api(RYU, dono_ryu)
    staff = Api(RYU, barbeiro_ryu)
    info = staff.get(PATH).json()["results"][0]
    assert info["paused"] == "customer"
    assert info["recent"][-1]["delivery"] == "accepted"
    path = f"{PATH}/{info['id']}/control"
    take = dict(action="take", revision=info["revision"])
    assert staff.post(path, take).status_code == 204
    assert owner.post(path, take).status_code == 409
    assert owner.post(path, dict(action="resume", revision=info["revision"] + 1)).status_code == 204
    bot.now += timedelta(seconds=1)
    bot.say(yes(old))
    assert not Booking.all_tenants.exists()
    assert bot.say(ASK).proposal


def test_crash(bot: Chat, ryu: Tenant) -> None:
    chat = bot.receive(ASK)
    tasks.sweep_chats.run()
    with tenant_context(ryu):
        t = engine.claim(chat.pk)
        assert t and not engine.claim(chat.pk)
        bot.now += timedelta(seconds=46)
        engine.run(ryu.pk, chat.pk)
        engine.finish(chat.pk, t.pk, model.Intent("create"))
    chat.refresh_from_db()
    assert chat.paused == "interrupted" and not Dispatch.all_tenants.exists()


@pytest.mark.django_db(transaction=True)
def test_parallel_confirmations(bot: Chat, ryu: Tenant) -> None:
    proposal = bot.say(ASK)
    chat = bot.receive(yes(proposal))
    bot.receive(yes(proposal))

    def work(_: int) -> None:
        try:
            engine.run(ryu.pk, chat.pk)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(work, range(2)))
    last = Dispatch.all_tenants.latest("pk")
    tasks.deliver.run(ryu.pk, last.pk)
    bot.now += timedelta(seconds=4)
    engine.run(ryu.pk, chat.pk)
    assert Dispatch.all_tenants.count() == 2
    assert Booking.all_tenants.count() == 1
    assert Turn.all_tenants.filter(state="done").count() == 3


def test_date_before_hour(bot: Chat) -> None:
    assert bot.say("Marcar 04/01/2027 10h").proposal
    assert bot.say("04/01/2027 123456").tool == "private"


@pytest.mark.django_db(transaction=True)
def test_web_and_agent_race(
    bot: Chat, guile: Professional, corte: Service, cliente_ryu: User
) -> None:
    from threading import Barrier

    from tests.test_booking_api import pedido

    other = "+5511922221111"
    proposal = bot.say(ASK, other)
    chat = bot.receive(yes(proposal), other)
    api = Api(RYU, cliente_ryu)
    session = api.client.session
    session["verified_customer"] = cliente_ryu.customer_session_id
    session.save()
    barrier = Barrier(2)

    def on_web() -> int:
        try:
            barrier.wait(timeout=10)
            return int(
                api.post(
                    "/api/v1/bookings", pedido(guile, corte, start="2027-01-04T09:00:00-03:00")
                ).status_code
            )
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        web = pool.submit(on_web)
        barrier.wait(timeout=10)
        engine.run(chat.tenant_id, chat.pk)
        result = web.result()
    winner = Booking.all_tenants.get()
    turn = Turn.all_tenants.latest("pk")
    if result == 201:
        assert winner.customer_id == cliente_ryu.pk and not turn.booking_id
        assert "09:30" in turn.answer
    else:
        assert result == 409 and winner.customer.phone == other and turn.booking_id == winner.pk


def test_human_during_inference(bot: Chat, dono_ryu: User, ryu: Tenant) -> None:
    chat = bot.receive(ASK)
    with tenant_context(ryu):
        started = engine.claim(chat.pk)
        assert started is not None
    api = Api(RYU, dono_ryu)
    path = f"{PATH}/{chat.pk}/control"
    assert api.post(path, dict(action="take", revision=chat.revision)).status_code == 204
    assert api.post(path, dict(action="resume", revision=chat.revision + 1)).status_code == 204
    with tenant_context(ryu):
        engine.finish(chat.pk, started.pk, model.Intent("create", "2027-01-04", "09:00"))
    assert not Dispatch.all_tenants.exists()
    assert not Booking.all_tenants.exists()


def test_pending_when_taken(bot: Chat, ryu: Tenant) -> None:
    chat = bot.receive(ASK)
    engine.run(ryu.pk, chat.pk)
    job = Dispatch.all_tenants.get()
    bot.receive("falar com o barbeiro")
    tasks.deliver.run(ryu.pk, job.pk)
    job.refresh_from_db()
    assert job.state == "expired"


def test_uncertain_previous(bot: Chat) -> None:
    order = bot.say(ASK)
    Dispatch.all_tenants.filter(turn=order).update(state="unknown", due=None)
    assert bot.say(yes(order)).state == "delivery"
    assert not Booking.all_tenants.exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_budget(bot: Chat, ryu: Tenant, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "AGENT_SHOP_TURNS", 1)
    one = bot.receive(ASK)
    two = bot.receive(ASK, "+5511987654321")

    def work(pk: int) -> None:
        try:
            engine.run(ryu.pk, pk)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(work, [one.pk, two.pk]))
    assert Turn.all_tenants.filter(state="budget").count() == 1
    assert Dispatch.all_tenants.count() == 1


def test_delivery_failure_without_new_message(bot: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    proposal = bot.say(ASK)
    Dispatch.all_tenants.filter(turn=proposal).update(state="unknown", due=None)
    monkeypatch.setattr(tasks, "publish_chat", engine.run)
    tasks.sweep_chats.run()
    assert Conversation.all_tenants.get().paused == "delivery"


def test_move_overlapping_original(bot: Chat) -> None:
    original = bot.say(yes(bot.say(ASK)))
    move = bot.say("remarcar amanhã 09:15")
    assert "09:15" in move.answer
    assert bot.say(yes(move)).booking_id != original.booking_id
    assert Booking.all_tenants.get(status="confirmed").slot.lower.minute == 15


def test_keep_time_while_choosing_professional(bot: Chat, zangief: Professional) -> None:
    assert "Com quem" in bot.say("marcar amanhã 10h").answer
    proposed = bot.say("Guile")
    assert proposed.proposal and "10:00" in proposed.answer


def test_private_storage(bot: Chat) -> None:
    order = bot.say("meu código é 123456")
    assert order.event and "123456" not in order.event.text
    assert order.model == "control"
    blocked = bot.say("falar com o barbeiro sobre o código 111111")
    assert blocked.tool == "human" and blocked.event and "111111" not in blocked.event.text


def test_deadline_is_never_overridden(bot: Chat, ryu: Tenant) -> None:
    bot.say(yes(bot.say(ASK)))
    ryu.booking_cancel_min_hours = 12
    ryu.save()
    proposal = bot.say("cancelar")
    result = bot.say(yes(proposal))
    assert "prazo" in result.answer and not result.booking_id
    assert Booking.all_tenants.get().is_active


def test_zero_external_budget(bot: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in dict(
        AGENT_MODEL="synthetic",
        AGENT_INPUT_RATE=2,
        AGENT_OUTPUT_RATE=3,
        AGENT_SHOP_BUDGET=0,
        AGENT_CHAT_BUDGET=50000,
    ).items():
        monkeypatch.setattr(settings, name, value)
    mock = Mock()
    monkeypatch.setattr(model, "predict", mock)
    assert bot.say(ASK).state == "budget"
    mock.assert_not_called()


def test_identity_changed_before_confirmation(bot: Chat, cliente_ryu: User) -> None:
    order = bot.say(ASK)
    cliente_ryu.phone = "+5511977770012"
    cliente_ryu.save()
    assert "mudaram" in bot.say(yes(order)).answer
    assert not Booking.all_tenants.exists()


@pytest.mark.django_db(transaction=True)
def test_web_write_with_agent_identity_lock(
    bot: Chat, ryu: Tenant, guile: Professional, corte: Service, cliente_ryu: User
) -> None:
    from threading import Event

    from django.db import connection, transaction

    from scheduling.services import criar_reserva

    chat = bot.receive(ASK)
    agenda_locked, customer_locked = Event(), Event()

    def web() -> int:
        try:
            with tenant_context(ryu), transaction.atomic():
                Professional.objects.select_for_update().get(pk=guile.pk)
                agenda_locked.set()
                assert customer_locked.wait(10)
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '2s'")
                return int(
                    criar_reserva(
                        professional=guile,
                        service=corte,
                        phone=cliente_ryu.phone,
                        inicio=datetime(2027, 1, 4, 12, tzinfo=UTC),
                    ).reserva.pk
                )
        finally:
            connections.close_all()

    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(web)
        assert agenda_locked.wait(10)
        with tenant_context(ryu), transaction.atomic():
            assert engine.customer(chat) == cliente_ryu
            customer_locked.set()
            assert result.result(10) == Booking.objects.get().pk


def test_composite_names(bot: Chat, ryu: Tenant, guile: Professional) -> None:
    with tenant_context(ryu):
        Service.objects.create(name="Barba", price="25", duration_minutes=30)
        combo = Service.objects.create(name="Corte e Barba", price="50", duration_minutes=60)
        Professional.objects.create(display_name="Ana")
        guile.display_name = "Ana Maria"
        guile.save()
    assert not bot.say("Marcar corte ou corte e barba amanhã às 9h").proposal
    assert not bot.say("Marcar corte e barba com Ana ou Ana Maria amanhã às 9h").proposal
    proposal = bot.say("Marcar corte e barba com Ana Maria amanhã às 9h")
    assert proposal.proposal["service"] == combo.pk
    assert proposal.proposal["professional"] == guile.pk
    assert bot.say(yes(proposal)).booking_id


def test_late_manual_message(bot: Chat, dono_ryu: User) -> None:
    chat = bot.receive("falar com o barbeiro")
    owner = Api(RYU, dono_ryu)
    path = f"{PATH}/{chat.pk}/control"
    bot.now += timedelta(seconds=20)
    assert owner.post(path, dict(action="resume", revision=chat.revision)).status_code == 204
    for delay in (10, 0):
        event = incoming(
            bot.c,
            sender=TELEFONE,
            external_id=str(uuid4()),
            text=ASK,
            timestamp=int(bot.now.timestamp()) - delay,
        )
        assert post(bot.c, event) == 200
        turn = Turn.all_tenants.latest("pk")
        assert turn.state == "manual" and not turn.due and not turn.started_at
    bot.now += timedelta(seconds=1)
    assert bot.say(ASK).proposal


def test_select_beyond_first_ten(
    bot: Chat, ryu: Tenant, guile: Professional, corte: Service
) -> None:
    from scheduling.services import criar_reserva

    with tenant_context(ryu):
        for i in range(11):
            last = criar_reserva(
                professional=guile,
                service=corte,
                phone=TELEFONE,
                inicio=datetime(2027, 1, 4, 12, tzinfo=UTC)
                + timedelta(weeks=i // 6, minutes=i % 6 * 30),
            ).reserva
        Booking.objects.filter(pk=last.pk).update(id=100001)
    assert "#100_001" not in bot.say("meus horários").answer
    assert not bot.say("cancelar #100_001", "+5511988881234").proposal
    assert bot.say("cancelar #100001").tool == "private"
    proposal = bot.say("cancelar #100_001")
    assert "#100_001" in proposal.answer
    assert bot.say(yes(proposal)).booking_id == 100001


@pytest.mark.parametrize("pk", [1234, 12345])
def test_reference_before_date(
    bot: Chat, pk: int, guile: Professional, corte: Service, ryu: Tenant
) -> None:
    from scheduling.services import criar_reserva

    with tenant_context(ryu):
        booking = criar_reserva(
            professional=guile,
            service=corte,
            phone=TELEFONE,
            inicio=datetime(2027, 1, 4, 12, tzinfo=UTC),
        ).reserva
        Booking.objects.filter(pk=booking.pk).update(id=pk)
    ref = f"#{pk:_}"
    assert ref in bot.say("meus horários").answer
    move = bot.say(f"remarcar {ref} 04/01 às 10h")
    assert move.proposal["original"] == pk
    assert bot.say(yes(move)).booking_id

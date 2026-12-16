import json
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from catalog.models import Professional, Service
from messaging import tasks
from messaging.agent import engine
from messaging.management.commands.pilot_check import report
from messaging.models import AccessCode, Conversation, Dispatch, Event
from messaging.pilot import permits
from tenants import tenant_context
from tenants.models import Tenant
from tests.support import RYU, Api
from tests.test_booking_api import TELEFONE
from tests.test_messaging import config, incoming, post

pytest_plugins = ["tests.test_booking_api"]


@pytest.fixture
def pilot(
    ryu: Tenant, guile: Professional, corte: Service, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    c = config(ryu)
    now = int(timezone.now().timestamp())
    for key, value in dict(
        PILOT_PHONE=TELEFONE,
        PILOT_START=str(now - 30),
        PILOT_END=str(now + 600),
        MESSAGING_URL="http://127.0.0.1:8790",
        MESSAGING_CHANNELS_SECRET=json.dumps([c]),
        REMINDER_HOURS=0,
        AGENT_MODEL="local-pt",
        AGENT_TENANTS=["ryu"],
        CUSTOMER_CODE_KEY=Fernet.generate_key().decode(),
    ).items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr(tasks, "publish_chat", Mock())
    monkeypatch.setattr(tasks, "publish", Mock())
    call_command("sync_channels", actor="demo")
    return c


@pytest.mark.parametrize(
    "key,value",
    [
        ("PILOT_PHONE", ""),
        ("PILOT_PHONE", "invalid"),
        ("PILOT_START", ""),
        ("PILOT_END", "bad"),
        ("PILOT_END", "9999999999"),
        ("AGENT_TENANTS", ["ryu", "ken"]),
    ],
)
def test_partial_configuration_blocks(
    pilot: dict[str, Any], ryu: Tenant, key: str, value: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, key, value)
    with tenant_context(ryu):
        assert not permits(TELEFONE)
    with pytest.raises(CommandError) as error:
        call_command("pilot_check", "preflight", "--rehearsal")
    assert TELEFONE not in str(error.value)


def test_no_other_participant(pilot: dict[str, Any]) -> None:
    other = "+5511999991111"
    assert post(pilot, incoming(pilot, sender=other)) == 200
    assert (
        post(pilot, incoming(pilot, sender=TELEFONE, timestamp=int(settings.PILOT_START) - 1))
        == 200
    )
    assert not Event.all_tenants.exists()
    result = Api(RYU).post("/api/v1/auth/code", dict(phone=other, purpose="first_booking"))
    assert result.status_code == 202 and "challenge" in result.json()
    assert not Dispatch.all_tenants.exists() and not AccessCode.all_tenants.exists()


def test_window_closes_after_commit(
    pilot: dict[str, Any], ryu: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert post(pilot, incoming(pilot, sender=TELEFONE)) == 200
    chat = Conversation.all_tenants.get()
    engine.run(ryu.pk, chat.pk)
    job = Dispatch.all_tenants.get()
    assert post(pilot, incoming(pilot, sender=TELEFONE, external_id=str(uuid4()))) == 200
    monkeypatch.setattr(settings, "PILOT_END", str(int(timezone.now().timestamp())))
    transport = Mock()
    monkeypatch.setattr(tasks, "request", transport)
    tasks.deliver.run(ryu.pk, job.pk)
    engine.run(ryu.pk, chat.pk)
    chat.refresh_from_db()
    assert chat.paused == "disabled" and Dispatch.all_tenants.get().state == "expired"
    transport.assert_not_called()


def test_preflight(pilot: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(CommandError):
        report(False, "preflight")
    with pytest.raises(CommandError):
        report(True, "evidence")
    gate = Mock()
    monkeypatch.setattr("messaging.management.commands.pilot_check.check_queues", gate)
    data = report(True, "preflight")
    gate.assert_called_once()
    assert data["mode"] == "rehearsal" and len(data["scope"]) == 64
    assert all(
        v not in json.dumps(data)
        for v in [TELEFONE, pilot["connection_id"], pilot["token"], pilot["webhook_secret"]]
    )
    monkeypatch.setattr(settings, "CUSTOMER_CODE_KEY", "")
    with pytest.raises(CommandError):
        report(True, "preflight")


def test_session_cannot_outlive_pilot(
    pilot: dict[str, Any],
    cliente_ryu: Any,
    monkeypatch: pytest.MonkeyPatch,
    corte: Service,
    guile: Professional,
) -> None:
    from tests.test_booking_api import pedido

    client = Api(RYU, cliente_ryu)
    session = client.client.session
    session["verified_customer"] = cliente_ryu.customer_session_id
    session.save()
    assert client.get("/api/v1/bookings/me").status_code == 200
    monkeypatch.setattr(settings, "PILOT_END", str(int(timezone.now().timestamp())))
    assert client.get("/api/v1/bookings/me").status_code == 403
    assert client.post("/api/v1/bookings", pedido(guile, corte)).status_code == 403


def test_real_configuration_checks_without_network(
    pilot: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("messaging.management.commands.pilot_check.check_queues", Mock())
    for key, value in dict(
        DEBUG=False,
        SESSION_COOKIE_SECURE=True,
        CSRF_COOKIE_SECURE=True,
        SECRET_KEY="x" * 64,
        SECURE_SSL_REDIRECT=True,
        CUSTOMER_VERIFICATION_REQUIRED=True,
        TENANT_BASE_DOMAINS=["demo.invalid"],
        ALLOWED_HOSTS=["localhost", ".demo.invalid"],
        MESSAGING_URL="https://transport.invalid",
    ).items():
        monkeypatch.setattr(settings, key, value)
    assert report(False, "preflight")["mode"] == "pilot"
    with pytest.raises(CommandError):
        report(True, "preflight")
    monkeypatch.setattr(settings, "ALLOWED_HOSTS", ["localhost"])
    with pytest.raises(CommandError):
        report(False, "preflight")


def test_inflight_inbound_after_deadline_is_not_acknowledged(
    pilot: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    stamp = int(timezone.now().timestamp()) - 2
    first = incoming(pilot, sender=TELEFONE, timestamp=stamp)
    assert post(pilot, first) == 200
    monkeypatch.setattr(settings, "PILOT_END", str(stamp + 1))
    assert post(pilot, first) == 200
    late = incoming(pilot, sender=TELEFONE, timestamp=stamp, external_id=str(uuid4()))
    assert post(pilot, late) == 409
    assert Event.all_tenants.count() == 1

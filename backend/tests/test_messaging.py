import hmac
import json
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connections, transaction
from django.test import Client
from django.utils import timezone

from accounts.models import User
from catalog.models import Professional, Service
from messaging import tasks
from messaging.channels import credentials
from messaging.models import Channel, Dispatch, Event
from tenants import tenant_context
from tenants.models import Tenant
from tests.support import KEN, RYU, Api
from tests.test_booking_api import reservar

pytest_plugins = ["tests.test_booking_api"]

URL = "/api/v1/messaging/events"


def config(tenant: Tenant) -> dict[str, Any]:
    return dict(
        project="booking",
        tenant=tenant.slug,
        connection_id=str(uuid4()),
        generation=1,
        token=secrets.token_urlsafe(),
        webhook_secret=secrets.token_urlsafe(),
    )


@pytest.fixture
def channels(ryu: Tenant, ken: Tenant, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    values = [config(ryu), config(ken)]
    monkeypatch.setattr(settings, "MESSAGING_URL", "http://127.0.0.1:8790")
    monkeypatch.setattr(settings, "MESSAGING_CHANNELS_SECRET", json.dumps(values))
    call_command("sync_channels", actor="test")
    return values


def incoming(c: dict[str, Any], **extra: Any) -> dict[str, Any]:
    event = dict(
        version=1,
        timestamp=int(time.time()),
        event_id=str(uuid4()),
        project=c["project"],
        connection_id=c["connection_id"],
        generation=c["generation"],
        kind="message",
        sender="+5511999999999",
        external_id="001",
        text="Olá",
    )
    return {**event, **extra}


def post(
    c: dict[str, Any],
    data: dict[str, Any],
    host: str = "localhost",
    offset: int = 0,
    raw: bytes | None = None,
) -> int:
    stamp = str(int(time.time()) + offset)
    body = raw or json.dumps(data).encode()
    signature = hmac.digest(
        c["webhook_secret"].encode(), stamp.encode() + b"." + body, "sha256"
    ).hex()
    response = Client(enforce_csrf_checks=True).post(
        URL,
        body,
        content_type="application/json",
        HTTP_HOST=host,
        HTTP_X_TIMESTAMP=stamp,
        HTTP_X_SIGNATURE=signature,
    )
    if response.status_code == 200:
        assert response.json() == {"event_id": data["event_id"]}
    return response.status_code


def test_auth_and_scope(channels: list[dict[str, Any]]) -> None:
    a, b = channels
    data = incoming(a)
    assert post(b, data) == 403
    assert post(a, data, KEN) == 403
    assert post(a, data, offset=-301) == 403
    assert post(a, data, offset=305) == 403
    assert post(a, incoming(a, project="other")) == 403
    assert post(a, incoming(a, generation=True)) == 403
    assert post(a, incoming(a, generation=2)) == 403
    assert not Event.all_tenants.exists()
    assert post(a, data, RYU) == post(a, data) == 200
    assert post(a, {**data, "text": "outra"}) == 409
    assert post(a, incoming(a)) == 409
    assert post(b, incoming(b, event_id=data["event_id"]), KEN) == 200
    assert Event.all_tenants.count() == 2


@pytest.mark.parametrize(
    "extra",
    [
        {"text": ""},
        {"text": "\x00"},
        {"sender": "x"},
        {"timestamp": True},
        {"event_id": "?"},
        {"tenant": "ken"},
        {"version": 2},
        {"kind": "other"},
    ],
)
def test_bad_event(channels: list[dict[str, Any]], extra: dict[str, Any]) -> None:
    c = channels[0]
    assert post(c, incoming(c, **extra)) in (400, 403)
    assert post(c, {}, raw=b'{"a":1,"a":2}') == 400
    assert not Event.all_tenants.exists()


def test_rotation(channels: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = channels
    rotated = {**a, "webhook_secret": secrets.token_urlsafe()}
    monkeypatch.setattr(settings, "MESSAGING_CHANNELS_SECRET", json.dumps([rotated, b]))
    with pytest.raises(CommandError):
        call_command("sync_channels", actor="test")
    assert Channel.all_tenants.filter(revoked_at=None).count() == 2
    rotated["generation"] = 2
    monkeypatch.setattr(settings, "MESSAGING_CHANNELS_SECRET", json.dumps([rotated]))
    with pytest.raises(CommandError):
        call_command("sync_channels", actor="test")
    rotated["token"] = secrets.token_urlsafe()
    monkeypatch.setattr(settings, "MESSAGING_CHANNELS_SECRET", json.dumps([rotated]))
    call_command("sync_channels", actor="test")
    assert post(a, incoming(a)) == 403
    assert post(b, incoming(b)) == 403
    assert post(rotated, incoming(rotated)) == 200
    assert Channel.all_tenants.filter(revoked_by="test").count() == 2


def test_config(channels: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = channels
    for key in ("tenant", "connection_id", "token", "webhook_secret"):
        monkeypatch.setattr(
            settings, "MESSAGING_CHANNELS_SECRET", json.dumps([a, {**b, key: a[key]}])
        )
        with pytest.raises(ImproperlyConfigured):
            credentials()
    monkeypatch.setattr(settings, "MESSAGING_CHANNELS_SECRET", json.dumps(channels))
    monkeypatch.setattr(settings, "MESSAGING_URL", "http://example.invalid")
    with pytest.raises(ImproperlyConfigured):
        credentials()


@pytest.fixture
def team(
    channels: list[dict[str, Any]], guile: Professional, corte: Service, dono_ryu: User
) -> tuple[Api, str]:
    owner = Api(RYU, dono_ryu)
    booking = reservar(owner, guile, corte)
    owner.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    return owner, f"/api/v1/bookings/{booking['id']}/send-link"


def test_staff_only(
    team: tuple[Api, str],
    barbeiro_ryu: User,
    zangief: Professional,
    corte: Service,
) -> None:
    owner, path = team
    assert owner.get(path).json() == {"enabled": True, "state": None}
    cliente = User.objects.get(phone="+5511999990003")
    for api in (Api(RYU), Api(RYU, cliente)):
        assert api.get(path).status_code == api.post(path, None).status_code == 403
    assert Api(RYU, barbeiro_ryu).post(path, None).status_code == 400
    assert owner.post(path, {"phone": "+5511999999999"}).status_code == 400
    other = reservar(owner, zangief, corte, phone="+5511999999998")
    url = f"/api/v1/bookings/{other['id']}/send-link"
    assert Api(RYU, barbeiro_ryu).get(url).status_code == 404
    assert owner.post(path, None).status_code == owner.post(path, None).status_code == 202
    assert owner.post(url, None).status_code == 409
    assert Dispatch.all_tenants.count() == 1


@pytest.fixture
def job(team: tuple[Api, str]) -> Dispatch:
    owner, path = team
    assert owner.post(path, None).status_code == 202
    row: Dispatch = Dispatch.all_tenants.get()
    return row


def test_worker_recovers_by_key(
    job: Dispatch, monkeypatch: pytest.MonkeyPatch, ken: Tenant
) -> None:
    transport = Mock(
        side_effect=[
            TimeoutError(),
            (200, dict(key=str(job.key), message_id=str(uuid4()), state="accepted")),
        ]
    )
    monkeypatch.setattr(tasks, "request", transport)
    tasks.deliver(ken.pk, job.pk)
    transport.assert_not_called()
    tasks.deliver(job.tenant_id, job.pk)
    tasks.deliver(job.tenant_id, job.pk)
    transport.assert_called_once()
    sent = transport.call_args.args[2]
    assert job.booking
    assert sent["recipient"] == job.booking.customer.phone
    assert sent["text"].startswith("Meu horário: https://ryu.localhost/r/")
    Dispatch.all_tenants.update(due=timezone.now())
    tasks.deliver(job.tenant_id, job.pk)
    assert transport.call_args.args[1] == f"/by-key/{job.key}"
    assert Dispatch.all_tenants.get().state == "accepted"


def test_status_before_response(job: Dispatch, channels: list[dict[str, Any]]) -> None:
    c, other = channels
    message_id = str(uuid4())

    def receipt(state: str, channel: dict[str, Any], mid: str = message_id) -> int:
        data = incoming(channel, kind="status", state=state, key=str(job.key), message_id=mid)
        for key in ["text", "sender", "external_id"]:
            del data[key]
        return post(channel, data)

    assert receipt("delivered", other) == 409
    assert receipt("delivered", c) == 200
    assert receipt("accepted", c) == 200
    assert receipt("unknown", c) == 200
    assert receipt("delivered", c, str(uuid4())) == 409
    assert Dispatch.all_tenants.get().state == "delivered"


@pytest.mark.parametrize("case", ["expired", "phone", "revoked", "limit"])
def test_no_post(case: str, job: Dispatch, monkeypatch: pytest.MonkeyPatch) -> None:
    if case == "expired":
        Dispatch.all_tenants.update(expires_at=timezone.now() - timedelta(seconds=2))
    elif case == "phone":
        assert job.booking
        customer = job.booking.customer
        customer.phone = "+5511999999998"
        customer.save()
    elif case == "limit":
        Dispatch.all_tenants.update(attempts=12)
    else:
        monkeypatch.setattr(settings, "MESSAGING_CHANNELS_SECRET", "[]")
        call_command("sync_channels", actor="test", allow_empty=True)
    request = Mock()
    monkeypatch.setattr(tasks, "request", request)
    tasks.deliver(job.tenant_id, job.pk)
    request.assert_not_called()
    assert Dispatch.all_tenants.get().due is None


def test_sql_scope(job: Dispatch, ken: Tenant) -> None:
    with tenant_context(ken):
        other = Channel.objects.get()
    with pytest.raises(IntegrityError), transaction.atomic():
        Dispatch.all_tenants.update(channel=other)


@pytest.mark.django_db(transaction=True)
def test_parallel_inbox(channels: list[dict[str, Any]]) -> None:
    c = channels[0]
    event = incoming(c)

    def run(_: int) -> int:
        try:
            return post(c, event)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(run, range(8))) == [200] * 8
    assert Event.all_tenants.count() == 1


def test_public_simulator(job: Dispatch, monkeypatch: pytest.MonkeyPatch) -> None:
    from threading import Thread

    from messaging.management.commands.simulate_channel import simulator
    from messaging.service import payload

    a, b = credentials().values()
    with simulator(0, [a, b], "delivered") as server:
        monkeypatch.setattr(settings, "MESSAGING_URL", f"http://127.0.0.1:{server.server_port}")
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            tasks.deliver(job.tenant_id, job.pk)
            result = Dispatch.all_tenants.get()
            assert result.state == "delivered"
            assert tasks.request(a, f"/{result.message_id}") == tasks.request(
                a, f"/by-key/{job.key}"
            )
            assert tasks.request(b, f"/{result.message_id}")[0] == 404
            with tenant_context(job.tenant):
                assert tasks.request(a, "", payload(job))[0] == 202
                assert tasks.request(a, "", {**payload(job), "text": "Outro"})[0] == 409
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.django_db(transaction=True)
def test_signed_simulator(channels: list[dict[str, Any]], live_server: Any) -> None:
    from urllib.parse import urlsplit

    from messaging.management.commands.simulate_channel import incoming

    port = urlsplit(live_server.url).port
    assert port
    for c in credentials().values():
        assert incoming(c, port) == 200
    assert Event.all_tenants.count() == 2


@pytest.mark.parametrize("state", ["queued", "sending", "accepted"])
def test_polling_limit(job: Dispatch, monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    Dispatch.all_tenants.update(attempts=11, state=state, message_id=uuid4())
    result = Dispatch.all_tenants.get()
    monkeypatch.setattr(
        tasks,
        "request",
        Mock(
            return_value=(
                200,
                {"key": str(job.key), "message_id": str(result.message_id), "state": state},
            )
        ),
    )
    tasks.deliver(job.tenant_id, job.pk)
    result = Dispatch.all_tenants.get()
    assert result.due is None
    assert result.state == ("accepted" if state == "accepted" else "unknown")


@pytest.mark.django_db(transaction=True)
def test_broker_unavailable_and_parallel_claim(
    team: tuple[Api, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, path = team
    monkeypatch.setattr(tasks, "publish", Mock(side_effect=ConnectionError))
    assert owner.post(path, None).status_code == 202
    job = Dispatch.all_tenants.get()
    publish = Mock()
    monkeypatch.setattr(tasks, "publish", publish)
    tasks.sweep()
    publish.assert_called_once_with(job.tenant_id, job.pk)
    transport = Mock(
        return_value=(202, dict(message_id=str(uuid4()), key=str(job.key), state="queued"))
    )
    monkeypatch.setattr(tasks, "request", transport)

    def run(_: int) -> None:
        try:
            tasks.deliver(job.tenant_id, job.pk)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(run, range(8)))
    transport.assert_called_once()
    assert Dispatch.all_tenants.get().state == "queued"


def test_callback_while_posting(
    job: Dispatch, channels: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    message_id = str(uuid4())

    def transport(*args: Any) -> tuple[int, dict[str, Any]]:
        c = channels[0]
        data = incoming(
            c, kind="status", state="delivered", message_id=message_id, key=str(job.key)
        )
        for key in ("text", "external_id", "sender"):
            del data[key]
        assert post(c, data) == 200
        return 202, dict(key=str(job.key), message_id=message_id, state="queued")

    monkeypatch.setattr(tasks, "request", transport)
    tasks.deliver(job.tenant_id, job.pk)
    assert Dispatch.all_tenants.get().state == "delivered"


def test_postgres_down_is_retryable(
    channels: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.db import OperationalError

    c = channels[0]
    data = incoming(c)
    with monkeypatch.context() as scoped:
        scoped.setattr(Channel.all_tenants, "select_related", Mock(side_effect=OperationalError))
        assert post(c, data) == 503
    assert not Event.all_tenants.exists()
    assert post(c, data) == 200


def test_truncated_acceptance_requires_lookup(
    job: Dispatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = Mock()
    monkeypatch.setattr("messaging.tasks.http.client.HTTPConnection", connection)
    response = connection.return_value.getresponse.return_value
    response.status = 202
    response.length = 3
    response.read.return_value = json.dumps(
        dict(key=str(job.key), state="accepted", message_id=str(uuid4()))
    ).encode()
    tasks.deliver(job.tenant_id, job.pk)
    job.refresh_from_db()
    assert not job.message_id and job.due and job.state == "pending"
    response.length = 0
    Dispatch.all_tenants.filter(pk=job.pk).update(due=timezone.now())
    tasks.deliver(job.tenant_id, job.pk)
    assert connection.return_value.request.call_args.args[:2] == (
        "GET",
        f"/v1/messages/by-key/{job.key}",
    )
    job.refresh_from_db()
    assert job.message_id and job.state == "accepted"

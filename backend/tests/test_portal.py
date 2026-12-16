import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from django.conf import settings
from django.db import connections
from django.test import Client
from django.utils import timezone

from accounts.models import Role, User
from catalog.models import Professional, Service
from messaging import reminders, tasks
from messaging.models import AccessCode, Consent, Dispatch
from scheduling.models import Booking
from tenants import tenant_context
from tenants.models import Tenant
from tests.support import KEN, RYU, Api
from tests.test_booking_api import BOOKINGS, TELEFONE, horario, pedido, reservar

pytest_plugins = ["tests.test_messaging"]
CODE = "/api/v1/auth/code"
VERIFY = CODE + "/verify"
ME = BOOKINGS + "/me"
PREF = "/api/v1/me/reminders"


@pytest.fixture
def transport(channels: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setattr(settings, "CUSTOMER_CODE_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "REMINDER_HOURS", 2)
    monkeypatch.setattr(tasks, "publish", Mock())

    def send(c: Any, path: str, data: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return 202, {"key": data["key"], "state": "accepted", "message_id": str(uuid4())}

    mock = Mock(side_effect=send)
    monkeypatch.setattr(tasks, "request", mock)
    return mock


def begin(api: Api, phone: str = TELEFONE, purpose: str = "first_booking") -> dict[str, Any]:
    body = {"phone": phone, "purpose": purpose}
    response = api.post(CODE, body)
    assert response.status_code == 202, response.content
    assert set(response.json()) == {"challenge"}
    return {**body, **response.json()}


def deliver(data: dict[str, Any], transport: Mock) -> dict[str, Any]:
    job = Dispatch.all_tenants.get(access__challenge=data["challenge"])
    tasks.deliver(job.tenant_id, job.pk)
    text = transport.call_args.args[2]["text"]
    return {**data, "code": re.findall(r"[0-9]{6}", text)[0]}


@pytest.fixture
def customer(transport: Mock) -> Api:
    api = Api(RYU)
    verified = api.post(VERIFY, {**deliver(begin(api), transport), "name": "Cliente"})
    assert verified.status_code == 200, verified.content
    assert verified.json()["name"] == "Cliente"
    api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    return api


def test_first_booking(transport: Mock, guile: Professional, corte: Service) -> None:
    api = Api(RYU)
    assert api.post(BOOKINGS, pedido(guile, corte)).status_code == 403
    assert not Booking.all_tenants.exists()
    data = begin(api)
    assert not User.objects.filter(phone=TELEFONE).exists()
    assert api.post(VERIFY, {**data, "code": "000000"}).status_code == 400
    verified = deliver(data, transport)
    code = AccessCode.all_tenants.get()
    assert not code.envelope and code.verifier != verified["code"]
    assert Api(KEN).post(VERIFY, verified).status_code == 400
    assert api.post(VERIFY, {**verified, "purpose": "customer_login"}).status_code == 400
    assert api.post(VERIFY, {**verified, "phone": "+5511999999998"}).status_code == 400
    assert api.post(VERIFY, verified).status_code == 200
    code.refresh_from_db()
    assert code.consumed_at and not code.verifier and not code.envelope
    assert Api(RYU).post(VERIFY, verified).status_code == 400
    assert api.post(BOOKINGS, pedido(guile, corte, phone="+5511999999998")).status_code == 403
    booking = reservar(api, guile, corte)
    assert api.get(ME).json()["results"][0]["id"] == booking["id"]
    assert api.get(BOOKINGS).status_code == 403
    api.host = KEN
    assert api.get(ME).status_code == 403


def test_code_csrf_and_staff(transport: Mock, dono_ryu: User) -> None:
    client = Client(enforce_csrf_checks=True)
    for url in (CODE, VERIFY):
        assert (
            client.post(url, {}, content_type="application/json", HTTP_HOST=RYU).status_code == 403
        )
    owner = Api(RYU, dono_ryu)
    assert owner.get(ME).status_code == owner.post(CODE, {}).status_code == 403
    for number in (dono_ryu.phone, TELEFONE):
        request = begin(Api(RYU), number, "customer_login")
        job = Dispatch.all_tenants.get(access__challenge=request["challenge"])
        tasks.deliver(job.tenant_id, job.pk)
        assert Api(RYU).post(VERIFY, {**request, "code": "123456"}).status_code == 400
    transport.assert_not_called()


@pytest.mark.parametrize("change", ["inactive", "role", "phone", "logout"])
def test_session_revocation(customer: Api, change: str) -> None:
    user = User.objects.get(phone=TELEFONE)
    if change == "logout":
        assert customer.post("/api/v1/auth/logout", None).status_code == 204
    else:
        if change == "inactive":
            user.is_active = False
        elif change == "role":
            user.role = Role.OWNER
        else:
            user.phone = "+5511999999998"
        user.save()
    assert customer.get(ME).status_code == 403
    assert customer.get(BOOKINGS).status_code == 403


def test_existing_login(transport: Mock, cliente_ryu: User) -> None:
    api = Api(RYU)
    request = deliver(begin(api, purpose="customer_login"), transport)
    assert api.post(VERIFY, {**request, "name": "Outra pessoa"}).json()["name"] == cliente_ryu.name
    assert api.get(ME).status_code == 200


def test_rate_limit_replacement_and_expiry(transport: Mock) -> None:
    api = Api(RYU)
    first = begin(api)
    assert api.post(CODE, first).status_code == 429
    AccessCode.all_tenants.update(created_at=timezone.now() - timedelta(minutes=2))
    second = begin(api)
    job = Dispatch.all_tenants.order_by("pk").first()
    assert job
    tasks.deliver(job.tenant_id, job.pk)
    transport.assert_not_called()
    assert not AccessCode.all_tenants.get(challenge=first["challenge"]).envelope
    verified = deliver(second, transport)
    AccessCode.all_tenants.update(created_at=timezone.now() - timedelta(minutes=2))
    begin(api)
    assert api.post(VERIFY, verified).status_code == 400
    AccessCode.all_tenants.update(
        created_at=timezone.now() - timedelta(minutes=2),
        expires_at=timezone.now() - timedelta(seconds=1),
    )
    assert api.post(CODE, first).status_code == 429
    tasks.maintenance()
    assert not AccessCode.all_tenants.exclude(envelope="").exists()
    assert not AccessCode.all_tenants.exclude(verifier="").exists()


def test_attempt_limit(transport: Mock) -> None:
    api = Api(RYU)
    data = deliver(begin(api), transport)
    for _ in range(5):
        assert (
            api.post(
                VERIFY, {**data, "code": "999999" if data["code"] != "999999" else "000000"}
            ).status_code
            == 400
        )
    assert api.post(VERIFY, data).status_code == 400
    assert AccessCode.all_tenants.get().attempts == 5
    assert not AccessCode.all_tenants.get().verifier


@pytest.mark.django_db(transaction=True)
def test_parallel_verify(transport: Mock) -> None:
    data = deliver(begin(Api(RYU)), transport)

    def run(_: int) -> int:
        try:
            return int(Api(RYU).post(VERIFY, data).status_code)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(run, range(4))) == [200, 400, 400, 400]


def test_my_reservations(
    customer: Api, guile: Professional, corte: Service, dono_ryu: User, transport: Mock
) -> None:
    first = reservar(customer, guile, corte)
    owner = Api(RYU, dono_ryu)
    other = reservar(owner, guile, corte, start=horario(60), phone="+5511999999998")
    for action in ("send-link", "cancel", "reschedule"):
        assert (
            customer.post(
                f"{ME}/{other['id']}/{action}",
                {"start": horario(90)} if action == "reschedule" else None,
            ).status_code
            == 404
        )
    assert customer.get(ME).json()["count"] == 1
    customer.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    path = f"{ME}/{first['id']}/reschedule"
    assert customer.post(path, {"start": horario(60)}).status_code == 409
    moved = customer.post(path, {"start": horario(30)})
    assert moved.status_code == 200, moved.content
    assert customer.post(path, {"start": horario(30)}).json() == moved.json()
    assert customer.post(path, {"start": horario(90)}).status_code == 409
    rows = customer.get(ME).json()["results"]
    assert len(rows) == 1 and rows[0]["rescheduled"]
    assert "token" not in rows[0] and "customer" not in rows[0]
    assert customer.get(ME + "?group=history").json()["count"] == 0
    path = f"{ME}/{moved.json()['id']}"
    customer.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    assert customer.post(path + "/send-link", {"phone": "+5511999999998"}).status_code == 400
    assert customer.post(path + "/send-link", None).status_code == 202
    assert customer.post(path + "/send-link", None).status_code == 202
    job = Dispatch.all_tenants.get(purpose="booking_link")
    tasks.deliver(job.tenant_id, job.pk)
    assert transport.call_args.args[2]["recipient"] == TELEFONE
    assert Consent.all_tenants.filter(purpose="booking_link").count() == 1
    customer.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    assert customer.post(path + "/cancel", None).status_code == 200
    assert customer.post(path + "/cancel", None).status_code == 200
    assert customer.get(ME).json()["count"] == 0
    assert customer.get(ME + "?group=history").json()["results"][0]["status"] == "cancelled"


def test_deadline_and_history(
    customer: Api, guile: Professional, corte: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = reservar(customer, guile, corte)
    row = Booking.all_tenants.get()
    from django.contrib.sessions.models import Session

    Session.objects.update(expire_date=row.slot.upper + timedelta(hours=1))
    customer.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    monkeypatch.setattr(timezone, "now", lambda: row.slot.lower - timedelta(minutes=5))
    url = f"{ME}/{item['id']}"
    assert customer.post(url + "/cancel", None).status_code == 409
    assert customer.post(url + "/reschedule", {"start": horario(60)}).status_code == 409
    monkeypatch.setattr(timezone, "now", lambda: row.slot.upper + timedelta(minutes=1))
    with tenant_context(row.tenant):
        Service.objects.filter(pk=corte.pk).update(name="Novo")
    history = customer.get(ME + "?group=history").json()["results"]
    assert history[0]["status"] == "confirmed" and history[0]["service_label"] == "Corte"


@pytest.mark.parametrize("action", ["send", "cancel", "reschedule", "revoke", "late", "phone"])
def test_reminders(
    customer: Api,
    guile: Professional,
    corte: Service,
    transport: Mock,
    monkeypatch: pytest.MonkeyPatch,
    ryu: Tenant,
    action: str,
) -> None:
    item = reservar(customer, guile, corte, start=horario(60))
    row = Booking.all_tenants.get()
    now = row.slot.lower - timedelta(hours=2)
    with tenant_context(ryu):
        reminders.schedule(now)
    assert not Dispatch.all_tenants.filter(purpose="reminder").exists()
    assert customer.post(PREF, {"enabled": True}).status_code == 200
    assert customer.post(PREF, {"enabled": True}).status_code == 200
    assert Consent.all_tenants.filter(purpose="reminder").count() == 1
    with tenant_context(ryu):
        reminders.schedule(now)
        reminders.schedule(now)
    job = Dispatch.all_tenants.get(purpose="reminder")
    customer.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    if action == "cancel":
        assert customer.post(f"{ME}/{item['id']}/cancel", None).status_code == 200
    elif action == "reschedule":
        assert (
            customer.post(f"{ME}/{item['id']}/reschedule", {"start": horario(90)}).status_code
            == 200
        )
    elif action == "revoke":
        assert customer.post(PREF, {"enabled": False}).status_code == 200
        assert Consent.all_tenants.filter(purpose="reminder").count() == 2
    elif action == "phone":
        user = row.customer
        user.phone = "+5511999999998"
        user.save()
    elif action == "late":
        now += timedelta(minutes=11)
    monkeypatch.setattr(timezone, "now", lambda: now)
    transport.reset_mock()
    tasks.deliver(ryu.pk, job.pk)
    tasks.deliver(ryu.pk, job.pk)
    if action == "send":
        transport.assert_called_once()
        payload = transport.call_args.args[2]
        assert "10:00" in payload["text"] and payload["purpose"] == "reminder"
    else:
        transport.assert_not_called()


@pytest.mark.parametrize(
    "case", ["expired", "inactive", "phone", "missing_key", "unavailable", "revoke"]
)
def test_denied_after_issue(
    transport: Mock, cliente_ryu: User, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    api = Api(RYU)
    data = begin(api, purpose="customer_login")
    row = AccessCode.all_tenants.get()
    job = Dispatch.all_tenants.get()
    if case == "unavailable":
        transport.side_effect = ConnectionError
    if case == "missing_key":
        monkeypatch.setattr(settings, "CUSTOMER_CODE_KEY", "")
    if case == "revoke":
        from django.core.management import call_command

        monkeypatch.setattr(settings, "MESSAGING_CHANNELS_SECRET", "[]")
        call_command("sync_channels", actor="test", allow_empty=True)
    if case == "phone":
        cliente_ryu.phone = "+5511999999996"
        cliente_ryu.save()
    if case == "inactive":
        cliente_ryu.is_active = False
        cliente_ryu.save()
    if case == "expired":
        AccessCode.all_tenants.update(expires_at=timezone.now() - timedelta(seconds=1))
    tasks.deliver(job.tenant_id, job.pk)
    if case != "unavailable":
        transport.assert_not_called()
    assert api.post(VERIFY, {**data, "code": "000000"}).status_code == 400
    assert api.get(ME).status_code == 403
    row.refresh_from_db()
    if case != "unavailable":
        assert not row.envelope


@pytest.mark.parametrize(
    ("hour", "minute", "delay", "expected"),
    [(7, 59, 1, False), (8, 0, 0, True), (19, 59, 0, True), (19, 59, 1, False), (20, 0, 0, False)],
)
def test_reminder_window(
    customer: Api,
    guile: Professional,
    corte: Service,
    ryu: Tenant,
    hour: int,
    minute: int,
    delay: int,
    expected: bool,
) -> None:
    from psycopg.types.range import Range

    reservar(customer, guile, corte)
    row = Booking.all_tenants.get()
    target = row.slot.lower.astimezone(ryu.tzinfo).replace(hour=hour, minute=minute)
    start = target + timedelta(hours=2)
    row.slot = Range(start, start + timedelta(minutes=30))
    with tenant_context(ryu):
        assert reminders.due_booking(row, target + timedelta(minutes=delay), 2) is expected


def test_unconfigured_production_fails_closed(
    monkeypatch: pytest.MonkeyPatch, guile: Professional, corte: Service
) -> None:
    monkeypatch.setattr(settings, "CUSTOMER_VERIFICATION_REQUIRED", True)
    api = Api(RYU)
    assert api.get("/api/v1/tenant").json()["customer_verification"]
    assert api.post(CODE, dict(phone=TELEFONE, purpose="first_booking")).status_code == 503
    assert api.post(BOOKINGS, pedido(guile, corte)).status_code == 403
    assert not Booking.all_tenants.exists()


def test_access_and_consent_scope(customer: Api, ken: Tenant) -> None:
    from django.db import IntegrityError, transaction

    other = User.objects.create_user(TELEFONE, tenant=ken)
    assert customer.post(PREF, {"enabled": True}).status_code == 200
    assert customer.get(PREF).json()["enabled"]
    for model in (AccessCode, Consent):
        with pytest.raises(IntegrityError), transaction.atomic():
            model.all_tenants.update(customer_id=other.pk)


@pytest.mark.parametrize("original", ["", "Nome existente"])
def test_verified_booking_only_completes_blank_name(
    cliente_ryu: User, transport: Mock, original: str
) -> None:
    cliente_ryu.name = original
    cliente_ryu.save()
    api = Api(RYU)
    data = deliver(begin(api), transport)
    expected = original or "Cliente"
    assert api.post(VERIFY, {**data, "name": "Cliente"}).json()["name"] == expected
    cliente_ryu.refresh_from_db()
    assert cliente_ryu.name == expected


def test_inactive_logout_cannot_restore_session(customer: Api) -> None:
    user = User.objects.get(phone=TELEFONE)
    user.is_active = False
    user.save()
    assert customer.post("/api/v1/auth/logout", None).status_code == 403
    user.is_active = True
    user.save()
    assert customer.get(ME).status_code == 403


@pytest.mark.parametrize("change", ["phone", "reassigned", "inactive", "role", "replay"])
def test_identity_must_still_match_at_booking(
    customer: Api, guile: Professional, corte: Service, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scheduling import views
    from scheduling.services import executar_uma_vez

    if change == "replay":
        reservar(customer, guile, corte)
    user = User.objects.get(phone=TELEFONE)

    def before_lock(*args: Any, **kwargs: Any) -> Any:
        if change == "inactive":
            user.is_active = False
        elif change == "role":
            user.role = Role.OWNER
        else:
            user.phone = "+5511999990009"
        user.save()
        if change == "reassigned":
            assert user.tenant is not None
            User.objects.create_user(TELEFONE, None, tenant=user.tenant)
        return executar_uma_vez(*args, **kwargs)

    monkeypatch.setattr(views, "executar_uma_vez", before_lock)
    result = customer.post(BOOKINGS, pedido(guile, corte))
    assert result.status_code == 403 and "token" not in result.json()
    assert Booking.all_tenants.count() == int(change == "replay")
    assert User.objects.filter(phone=TELEFONE).exists() == (
        change in ("role", "inactive", "reassigned")
    )


@pytest.mark.parametrize("change", ["active", "phone", "role"])
def test_old_session_stays_invalid_after_identity_restored(customer: Api, change: str) -> None:
    user = User.objects.get(phone=TELEFONE)
    if change == "active":
        User.objects.filter(pk=user.pk).update(is_active=False)
        User.objects.filter(pk=user.pk).update(is_active=True)
    elif change == "phone":
        user.phone = "+5511999990009"
        user.save()
        user.phone = TELEFONE
        user.save()
    else:
        user.role = Role.OWNER
        user.save()
        user.role = Role.CLIENT
        user.save()
    assert customer.get(ME).status_code == 403


def test_access_code_cannot_survive_reactivation(transport: Mock, cliente_ryu: User) -> None:
    api = Api(RYU)
    data = deliver(begin(api, purpose="customer_login"), transport)
    User.objects.filter(pk=cliente_ryu.pk).update(is_active=False)
    User.objects.filter(pk=cliente_ryu.pk).update(is_active=True)
    assert api.post(VERIFY, data).status_code == 400
    AccessCode.all_tenants.update(created_at=timezone.now() - timedelta(minutes=2))
    fresh = deliver(begin(api, purpose="customer_login"), transport)
    assert api.post(VERIFY, fresh).status_code == 200
    assert api.get(ME).status_code == 200


def test_staff_must_sign_in_after_reactivation(dono_ryu: User) -> None:
    api = Api(RYU, dono_ryu)
    User.objects.filter(pk=dono_ryu.pk).update(is_active=False)
    User.objects.filter(pk=dono_ryu.pk).update(is_active=True)
    assert api.get("/api/v1/auth/me").status_code == 403
    assert Api(RYU, dono_ryu).get("/api/v1/auth/me").status_code == 200


@pytest.mark.django_db(transaction=True)
def test_code_verification_locks_identity(
    transport: Mock, cliente_ryu: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.db import transaction

    from messaging import access

    api = Api(RYU)
    data = deliver(begin(api, purpose="customer_login"), transport)
    original = access.verification_tag

    def editable() -> bool:
        try:
            with transaction.atomic():
                return (
                    User.objects.select_for_update(skip_locked=True)
                    .filter(pk=cliente_ryu.pk)
                    .exists()
                )
        finally:
            connections.close_all()

    def check_lock(*args: Any) -> str:
        with ThreadPoolExecutor(1) as pool:
            assert not pool.submit(editable).result(timeout=5)
        return original(*args)

    monkeypatch.setattr(access, "verification_tag", check_lock)
    assert api.post(VERIFY, data).status_code == 200
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(editable).result(timeout=5)


@pytest.mark.parametrize("deadline", ["code", "pilot"])
def test_deadline_during_customer_lock(
    transport: Mock, cliente_ryu: User, deadline: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from messaging import access

    api = Api(RYU)
    data = deliver(begin(api, purpose="customer_login"), transport)
    original = access.customer_for
    later = AccessCode.all_tenants.get().expires_at
    if deadline == "pilot":
        later = timezone.now() + timedelta(seconds=30)
        monkeypatch.setattr(settings, "AGENT_TENANTS", ["ryu"])
        monkeypatch.setattr(settings, "PILOT_PHONE", TELEFONE)
        monkeypatch.setattr(settings, "PILOT_START", str(int(later.timestamp()) - 60))
        monkeypatch.setattr(settings, "PILOT_END", str(int(later.timestamp())))

    def delayed(code: AccessCode, *, lock: bool) -> User | None:
        current = original(code, lock=lock)
        assert current == cliente_ryu
        monkeypatch.setattr(timezone, "now", lambda: later)
        return current

    monkeypatch.setattr(access, "customer_for", delayed)
    assert api.post(VERIFY, data).status_code == 400
    assert not AccessCode.all_tenants.get().consumed_at
    assert not Consent.all_tenants.exists()

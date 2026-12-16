from io import StringIO
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError

from accounts.models import Role, User
from catalog.models import Professional, Service
from messaging.management.commands.pilot_check import available
from scheduling.models import Availability
from tenants import tenant_context
from tenants.models import Tenant
from tests.support import RYU, SENHA, Api

pytestmark = pytest.mark.django_db
PHONE = "+5511999990001"


def run(phone: str = PHONE, password: str = SENHA) -> str:
    output = StringIO()
    with patch("sys.stdin", StringIO(f"{phone}\n{password}\n")):
        call_command("seed_ryu", "--stdin", stdout=output)
    assert phone not in output.getvalue() and password not in output.getvalue()
    return output.getvalue()


def test_seed_and_repeat() -> None:
    assert "criada" in run()
    owner = User.objects.get()
    assert "Sem alterações" in run()
    assert User.objects.get().password == owner.password
    assert not owner.is_staff and not owner.is_superuser and owner.role == Role.OWNER
    assert Api(RYU, owner).get("/api/v1/auth/me").json()["role"] == Role.OWNER
    with tenant_context(Tenant.objects.get(slug="ryu")):
        assert Professional.objects.get().user == owner
        assert Service.objects.get().name == "Corte"
        assert Availability.objects.count() == 6
        assert available()


@pytest.mark.parametrize(("phone", "password"), [("123", SENHA), (PHONE, "123"), (PHONE, " " * 15)])
def test_invalid(phone: str, password: str) -> None:
    with pytest.raises(CommandError):
        run(phone, password)
    assert not Tenant.objects.exists()


def test_no_overwrite() -> None:
    run()
    original = User.objects.get()
    for args in [(PHONE, SENHA + "!"), ("+5511999990002", SENHA)]:
        with pytest.raises(CommandError):
            run(*args)
    assert User.objects.get().password == original.password
    assert User.objects.get().phone == PHONE


def test_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "PILOT_PHONE", PHONE)
    with pytest.raises(CommandError):
        run()
    monkeypatch.setattr(settings, "PILOT_PHONE", "")
    Tenant.objects.create(slug="ken", name="Ken")
    with pytest.raises(CommandError):
        run()
    assert not User.objects.exists() and Tenant.objects.get().slug == "ken"


def test_rollback() -> None:
    with (
        patch.object(Availability, "save", side_effect=IntegrityError),
        pytest.raises(CommandError),
    ):
        run()
    assert not Tenant.objects.exists() and not User.objects.exists()

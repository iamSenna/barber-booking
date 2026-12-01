"""GET /api/v1/health: 200 com banco e Redis de pé, 503 quando algum cai."""

import pytest
from django.test import Client

from core import views

URL = "/api/v1/health"


def _falha() -> None:
    raise ConnectionError("fora do ar")


@pytest.mark.django_db
def test_health_ok(client: Client) -> None:
    response = client.get(URL)

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok", "cache": "ok"}}


@pytest.mark.django_db
@pytest.mark.parametrize("check", ["database", "cache"])
def test_health_503_quando_dependencia_cai(
    client: Client, monkeypatch: pytest.MonkeyPatch, check: str
) -> None:
    monkeypatch.setitem(views.CHECKS, check, _falha)

    response = client.get(URL)

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "error"
    assert body["checks"][check] == "error"


@pytest.mark.django_db
def test_health_nao_exige_login_e_so_aceita_get(client: Client) -> None:
    assert client.get(URL).status_code == 200
    assert client.post(URL).status_code == 405

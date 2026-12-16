"""Issue #6: `GET /api/v1/tenant`, o que a SPA lê no boot para aplicar o tema da barbearia."""

import pytest
from django.test import Client

from tenants.models import Tenant

TENANT = "/api/v1/tenant"
TEMA = {"colors": {"primary": "#c8102e", "background": "#111111"}, "radius": "12px"}


@pytest.fixture
def ryu(db: None) -> Tenant:
    return Tenant.objects.create(slug="ryu", name="Barbearia do Ryu", theme=TEMA)


def test_host_de_tenant_devolve_a_barbearia_sem_login(client: Client, ryu: Tenant) -> None:
    resposta = client.get(TENANT, HTTP_HOST="ryu.localhost")

    assert resposta.status_code == 200
    assert resposta.json() == {
        "slug": "ryu",
        "name": "Barbearia do Ryu",
        "timezone": "America/Sao_Paulo",
        "theme": TEMA,
        "booking_horizon_days": 30,
        "customer_verification": False,
    }


def test_tema_vazio_vem_como_objeto_vazio(client: Client, db: None) -> None:
    Tenant.objects.create(slug="ken", name="Ken Cortes")

    assert client.get(TENANT, HTTP_HOST="ken.localhost").json()["theme"] == {}


@pytest.mark.parametrize("host", ["localhost", "admin.localhost", "127.0.0.1"])
def test_host_da_plataforma_e_404(client: Client, ryu: Tenant, host: str) -> None:
    resposta = client.get(TENANT, HTTP_HOST=host)

    assert resposta.status_code == 404
    assert resposta.json()["code"] == "platform_host"
    assert "plataforma" in resposta.json()["detail"]


def test_tenant_inativo_ou_inexistente_e_404_com_outro_code(client: Client, ryu: Tenant) -> None:
    # A SPA mostra "barbearia não encontrada", não a página da plataforma.
    ryu.is_active = False
    ryu.save()

    for host in ("ryu.localhost", "guile.localhost"):
        resposta = client.get(TENANT, HTTP_HOST=host)
        assert resposta.status_code == 404
        assert resposta.json()["code"] == "tenant_not_found"

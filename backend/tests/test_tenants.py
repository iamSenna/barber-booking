"""Issue #4: tenant pelo host, contexto, manager filtrado e isolamento entre barbearias."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import Client

from tenants import (
    TenantMismatch,
    TenantRequired,
    current_tenant,
    require_tenant,
    tenant_context,
)
from tenants.middleware import host_label
from tenants.models import Tenant
from tests.testapp.models import Note

HEALTH = "/api/v1/health"
# Rota que existe em qualquer host e não exige login: serve para ver se o middleware deixou
# a requisição passar e com qual tenant.
ADMIN_LOGIN = "/admin/login/"


@pytest.fixture
def ryu(db: None) -> Tenant:
    return Tenant.objects.create(slug="ryu", name="Barbearia do Ryu")


@pytest.fixture
def ken(db: None) -> Tenant:
    return Tenant.objects.create(slug="ken", name="Ken Cortes")


# --- model Tenant -------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "slug", sorted({"www", "api", "admin", "painel", "hml", "static", "media"})
)
def test_slug_reservado_nao_vira_tenant(slug: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        Tenant.objects.create(slug=slug, name="x")
    assert excinfo.value.error_dict["slug"][0].code == "reserved"


@pytest.mark.django_db
@pytest.mark.parametrize("slug", ["Ryu", "-ryu", "ryu-", "ryu_barber", "ryu.app", "a" * 64])
def test_slug_precisa_ser_rotulo_dns(slug: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        Tenant.objects.create(slug=slug, name="x")
    assert "slug" in excinfo.value.error_dict


@pytest.mark.django_db
def test_fuso_invalido_e_recusado() -> None:
    with pytest.raises(ValidationError) as excinfo:
        Tenant.objects.create(slug="ryu", name="x", timezone="Marte/Olympus")
    assert excinfo.value.error_dict["timezone"][0].code == "invalid_timezone"


def test_tenant_padrao(ryu: Tenant) -> None:
    assert ryu.timezone == "America/Sao_Paulo"
    assert ryu.tzinfo.key == "America/Sao_Paulo"
    assert ryu.theme == {}
    assert ryu.is_active is True
    assert str(ryu) == "ryu"


# --- contexto -----------------------------------------------------------------------------


def test_sem_contexto_nao_ha_tenant() -> None:
    assert current_tenant() is None
    with pytest.raises(TenantRequired):
        require_tenant()


def test_tenant_context_ativa_e_restaura(ryu: Tenant, ken: Tenant) -> None:
    with tenant_context(ryu):
        assert current_tenant() == ryu
        with tenant_context(ken):
            assert require_tenant() == ken
        assert current_tenant() == ryu
        with tenant_context(None):
            assert current_tenant() is None
        assert current_tenant() == ryu
    assert current_tenant() is None


def test_tenant_context_restaura_com_excecao(ryu: Tenant) -> None:
    with pytest.raises(RuntimeError), tenant_context(ryu):
        raise RuntimeError("boom")
    assert current_tenant() is None


# --- host → tenant ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "label"),
    [
        ("ryu.localhost", "ryu"),
        ("ryu.localhost:8000", "ryu"),
        ("RYU.localhost", "ryu"),
        ("localhost", None),
        ("localhost:8000", None),
        ("testserver", None),
        ("api", None),
        ("127.0.0.1", None),
        ("127.0.0.1:8000", None),
        ("[::1]:8000", None),
        ("www.localhost", None),
        ("api.localhost", None),
        ("admin.localhost", None),
        ("a.b.localhost", None),
    ],
)
def test_host_label(host: str, label: str | None) -> None:
    assert host_label(host) == label


def test_host_label_em_dominio_proprio(settings: object) -> None:
    # Host permitido no ALLOWED_HOSTS mas fora dos domínios base: o primeiro rótulo decide.
    assert host_label("ryu.barbeariadoryu.com.br") == "ryu"
    assert host_label("www.barbeariadoryu.com.br") is None


@pytest.mark.django_db
def test_host_do_tenant_resolve(ryu: Tenant, client: Client) -> None:
    response = client.get(ADMIN_LOGIN, HTTP_HOST="ryu.localhost")
    assert response.status_code == 200
    assert response.wsgi_request.tenant == ryu  # type: ignore[attr-defined]


@pytest.mark.django_db
def test_host_da_plataforma_segue_sem_tenant(ryu: Tenant, client: Client) -> None:
    for host in ("localhost", "127.0.0.1", "admin.localhost"):
        response = client.get(ADMIN_LOGIN, HTTP_HOST=host)
        assert response.status_code == 200, host
        assert response.wsgi_request.tenant is None, host  # type: ignore[attr-defined]


@pytest.mark.django_db
def test_host_desconhecido_responde_404(client: Client) -> None:
    response = client.get(ADMIN_LOGIN, HTTP_HOST="ninguem.localhost")
    assert response.status_code == 404
    assert response.json() == {"detail": "Barbearia não encontrada."}


@pytest.mark.django_db
def test_tenant_inativo_responde_404(ryu: Tenant, client: Client) -> None:
    ryu.is_active = False
    ryu.save()
    assert client.get(ADMIN_LOGIN, HTTP_HOST="ryu.localhost").status_code == 404


@pytest.mark.django_db
def test_health_responde_em_qualquer_host(client: Client) -> None:
    assert client.get(HEALTH, HTTP_HOST="ninguem.localhost").status_code == 200
    assert client.get(HEALTH, HTTP_HOST="localhost").status_code == 200


@pytest.mark.django_db
def test_contexto_e_limpo_depois_da_requisicao(ryu: Tenant, client: Client) -> None:
    client.get(ADMIN_LOGIN, HTTP_HOST="ryu.localhost")
    assert current_tenant() is None


# --- TenantModel: isolamento (ADR 0002, item 6) --------------------------------------------


@pytest.mark.django_db
def test_um_tenant_nao_le_altera_nem_apaga_dado_do_outro(ryu: Tenant, ken: Tenant) -> None:
    with tenant_context(ryu):
        nota_ryu = Note.objects.create(title="corte")
    with tenant_context(ken):
        Note.objects.create(title="barba")

    with tenant_context(ken):
        assert list(Note.objects.values_list("title", flat=True)) == ["barba"]
        assert not Note.objects.filter(pk=nota_ryu.pk).exists()
        assert Note.objects.filter(pk=nota_ryu.pk).update(title="hackeado") == 0
        apagados, _ = Note.objects.filter(pk=nota_ryu.pk).delete()
        assert apagados == 0
        with pytest.raises(Note.DoesNotExist):
            Note.objects.get(pk=nota_ryu.pk)

    with tenant_context(ryu):
        nota_ryu.refresh_from_db()
        assert nota_ryu.title == "corte"

    assert Note.all_tenants.count() == 2


@pytest.mark.django_db
def test_manager_padrao_recusa_operar_sem_tenant(ryu: Tenant) -> None:
    with tenant_context(ryu):
        Note.objects.create(title="corte")

    with pytest.raises(TenantRequired):
        Note.objects.count()
    with pytest.raises(TenantRequired):
        Note(title="solta").save()
    # O manager explícito continua funcionando para a plataforma.
    assert Note.all_tenants.count() == 1


@pytest.mark.django_db
def test_save_preenche_o_tenant_corrente_e_recusa_outro(ryu: Tenant, ken: Tenant) -> None:
    with tenant_context(ryu):
        nota = Note.objects.create(title="corte")
        assert nota.tenant == ryu

    with tenant_context(ken), pytest.raises(TenantMismatch):
        nota.title = "roubada"
        nota.save()
    with tenant_context(ken), pytest.raises(TenantMismatch):
        Note(tenant=ryu, title="plantada").save()


@pytest.mark.django_db
def test_chave_de_negocio_e_composta_com_o_tenant(ryu: Tenant, ken: Tenant) -> None:
    with tenant_context(ryu):
        Note.objects.create(title="corte")
    with tenant_context(ken):
        Note.objects.create(title="corte")  # mesmo título, outro tenant: pode
    with tenant_context(ryu), pytest.raises(IntegrityError):
        Note.objects.create(title="corte")


@pytest.mark.django_db
def test_tenant_com_dados_nao_pode_ser_apagado(ryu: Tenant) -> None:
    from django.db.models import ProtectedError

    with tenant_context(ryu):
        Note.objects.create(title="corte")
    with pytest.raises(ProtectedError):
        ryu.delete()

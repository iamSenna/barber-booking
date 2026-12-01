"""Issue #12: catálogo (profissionais e serviços). Dono escreve, público lê só os ativos,
nada cruza de uma barbearia para outra."""

from typing import Any

import pytest
from django.core.cache import cache
from django.test import Client

from accounts.models import Role, User
from catalog.models import Professional, Service, ServiceProfessional
from tenants import tenant_context
from tenants.models import Tenant

CSRF = "/api/v1/auth/csrf"
LOGIN = "/api/v1/auth/login"
PROFESSIONALS = "/api/v1/catalog/professionals"
SERVICES = "/api/v1/catalog/services"
RYU = "ryu.localhost"
KEN = "ken.localhost"
SENHA = "corte-e-barba-2026"
CORTE = {"name": "Corte", "duration_minutes": 30, "price": "35.00"}


@pytest.fixture(autouse=True)
def _limpa_throttle() -> None:
    cache.clear()


@pytest.fixture
def ryu(db: None) -> Tenant:
    return Tenant.objects.create(slug="ryu", name="Barbearia do Ryu")


@pytest.fixture
def ken(db: None) -> Tenant:
    return Tenant.objects.create(slug="ken", name="Ken Cortes")


@pytest.fixture
def dono_ryu(ryu: Tenant) -> User:
    return User.objects.create_user(
        "+5511999990001", SENHA, tenant=ryu, role=Role.OWNER, name="Ryu"
    )


@pytest.fixture
def barbeiro_ryu(ryu: Tenant) -> User:
    return User.objects.create_user(
        "+5511999990002", SENHA, tenant=ryu, role=Role.PROFESSIONAL, name="Guile"
    )


@pytest.fixture
def cliente_ryu(ryu: Tenant) -> User:
    return User.objects.create_user("+5511999990003", SENHA, tenant=ryu, name="Chun-Li")


@pytest.fixture
def dono_ken(ken: Tenant) -> User:
    return User.objects.create_user(
        "+5511999990001", SENHA, tenant=ken, role=Role.OWNER, name="Ken"
    )


class Api:
    """Cliente HTTP de um host, com login real (CSRF + sessão) e o token renovado por chamada."""

    def __init__(self, host: str, user: User | None = None) -> None:
        self.client = Client()
        self.host = host
        if user is not None:
            self.client.get(CSRF, HTTP_HOST=host)
            resposta = self.client.post(
                LOGIN,
                {"phone": user.phone, "password": SENHA},
                content_type="application/json",
                HTTP_HOST=host,
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            assert resposta.status_code == 200, resposta.content

    def get(self, url: str) -> Any:
        return self.client.get(url, HTTP_HOST=self.host)

    def send(self, method: str, url: str, data: Any) -> Any:
        if "csrftoken" not in self.client.cookies:
            self.client.get(CSRF, HTTP_HOST=self.host)
        return getattr(self.client, method)(
            url,
            data,
            content_type="application/json",
            HTTP_HOST=self.host,
            HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
        )

    def post(self, url: str, data: Any) -> Any:
        return self.send("post", url, data)

    def patch(self, url: str, data: Any) -> Any:
        return self.send("patch", url, data)


def ids(resposta: Any) -> list[int]:
    return [item["id"] for item in resposta.json()]


# --- dono: cria, edita, desativa -----------------------------------------------------------


def test_dono_cria_edita_e_desativa_servico(dono_ryu: User) -> None:
    dono = Api(RYU, dono_ryu)

    criado = dono.post(SERVICES, CORTE)
    assert criado.status_code == 201, criado.content
    assert criado.json() == {
        "id": criado.json()["id"],
        "name": "Corte",
        "duration_minutes": 30,
        "price": "35.00",
        "is_active": True,
        "professional_ids": [],
    }
    url = f"{SERVICES}/{criado.json()['id']}"

    editado = dono.patch(url, {"name": "Corte degradê", "price": "45.00"})
    assert editado.status_code == 200
    assert (editado.json()["name"], editado.json()["price"]) == ("Corte degradê", "45.00")

    assert dono.patch(url, {"is_active": False}).status_code == 200
    # O dono continua vendo o desativado; o público não.
    assert ids(dono.get(SERVICES)) == [criado.json()["id"]]
    assert dono.get(url).status_code == 200
    publico = Api(RYU)
    assert ids(publico.get(SERVICES)) == []
    assert publico.get(url).status_code == 404


def test_dono_cria_profissional_com_e_sem_conta(dono_ryu: User, barbeiro_ryu: User) -> None:
    dono = Api(RYU, dono_ryu)

    com_conta = dono.post(PROFESSIONALS, {"user": barbeiro_ryu.pk, "display_name": "Guile"})
    assert com_conta.status_code == 201, com_conta.content
    assert com_conta.json() == {
        "id": com_conta.json()["id"],
        "user": barbeiro_ryu.pk,
        "display_name": "Guile",
        "is_active": True,
    }

    sem_conta = dono.post(PROFESSIONALS, {"display_name": "Dhalsim"})
    assert sem_conta.status_code == 201, sem_conta.content
    assert sem_conta.json()["user"] is None

    # O dono que também atende aponta a própria conta.
    dono_atende = dono.post(PROFESSIONALS, {"user": dono_ryu.pk, "display_name": "Ryu"})
    assert dono_atende.status_code == 201, dono_atende.content

    url = f"{PROFESSIONALS}/{com_conta.json()['id']}"
    assert dono.patch(url, {"is_active": False}).status_code == 200
    # Ordem alfabética pelo nome de exibição; o desativado (Guile) fica de fora.
    assert ids(Api(RYU).get(PROFESSIONALS)) == [sem_conta.json()["id"], dono_atende.json()["id"]]


def test_conta_de_cliente_ou_de_outra_barbearia_nao_vira_profissional(
    dono_ryu: User, cliente_ryu: User, dono_ken: User
) -> None:
    dono = Api(RYU, dono_ryu)

    cliente = dono.post(PROFESSIONALS, {"user": cliente_ryu.pk, "display_name": "Chun-Li"})
    assert cliente.status_code == 400
    assert "cliente" in cliente.json()["user"][0]

    # Conta de outra barbearia: "não existe", sem dizer que é de outra.
    outra = dono.post(PROFESSIONALS, {"user": dono_ken.pk, "display_name": "Ken"})
    assert outra.status_code == 400
    assert "user" in outra.json()
    assert "barbearia" not in outra.json()["user"][0]


def test_servico_restrito_a_profissionais_da_propria_barbearia(
    dono_ryu: User, ryu: Tenant, ken: Tenant
) -> None:
    with tenant_context(ryu):
        guile = Professional.objects.create(display_name="Guile")
        dhalsim = Professional.objects.create(display_name="Dhalsim")
    with tenant_context(ken):
        blanka = Professional.objects.create(display_name="Blanka")
    dono = Api(RYU, dono_ryu)

    criado = dono.post(SERVICES, {**CORTE, "professional_ids": [guile.pk, dhalsim.pk]})
    assert criado.status_code == 201, criado.content
    assert sorted(criado.json()["professional_ids"]) == sorted([guile.pk, dhalsim.pk])
    url = f"{SERVICES}/{criado.json()['id']}"

    assert dono.patch(url, {"professional_ids": [blanka.pk]}).status_code == 400

    # Profissional desativado some da restrição vista pelo público, não da do dono.
    dono.patch(f"{PROFESSIONALS}/{dhalsim.pk}", {"is_active": False})
    assert sorted(dono.get(url).json()["professional_ids"]) == sorted([guile.pk, dhalsim.pk])
    assert Api(RYU).get(url).json()["professional_ids"] == [guile.pk]

    assert dono.patch(url, {"professional_ids": []}).status_code == 200
    assert dono.get(url).json()["professional_ids"] == []
    with tenant_context(ryu):
        assert ServiceProfessional.objects.count() == 0


@pytest.mark.parametrize(
    ("campo", "valor"),
    [("duration_minutes", 3), ("duration_minutes", 481), ("price", "-1.00"), ("name", "  ")],
)
def test_servico_invalido_e_400(dono_ryu: User, campo: str, valor: Any) -> None:
    resposta = Api(RYU, dono_ryu).post(SERVICES, {**CORTE, campo: valor})

    assert resposta.status_code == 400
    assert campo in resposta.json()


def test_nome_repetido_na_barbearia_e_400_nao_500(dono_ryu: User, dono_ken: User) -> None:
    assert Api(RYU, dono_ryu).post(SERVICES, CORTE).status_code == 201
    repetido = Api(RYU, dono_ryu).post(SERVICES, {**CORTE, "name": " Corte "})
    assert repetido.status_code == 400
    assert "name" in repetido.json()
    # Mesmo nome em outra barbearia é outro serviço.
    assert Api(KEN, dono_ken).post(SERVICES, CORTE).status_code == 201


def test_nao_ha_delete(dono_ryu: User, ryu: Tenant) -> None:
    with tenant_context(ryu):
        corte = Service.objects.create(**CORTE)
    dono = Api(RYU, dono_ryu)

    resposta = dono.client.delete(f"{SERVICES}/{corte.pk}", HTTP_HOST=RYU)
    assert resposta.status_code == 405


# --- quem pode escrever ---------------------------------------------------------------------


def test_anonimo_cliente_e_profissional_nao_escrevem(
    ryu: Tenant, cliente_ryu: User, barbeiro_ryu: User
) -> None:
    with tenant_context(ryu):
        corte = Service.objects.create(**CORTE)

    assert Api(RYU).post(SERVICES, CORTE).status_code == 403
    assert Api(RYU, cliente_ryu).post(PROFESSIONALS, {"display_name": "Eu"}).status_code == 403
    barbeiro = Api(RYU, barbeiro_ryu)
    assert barbeiro.patch(f"{SERVICES}/{corte.pk}", {"price": "1.00"}).status_code == 403
    assert barbeiro.get(f"{SERVICES}/{corte.pk}").status_code == 200


# --- leitura pública e isolamento -----------------------------------------------------------


def test_anonimo_lista_so_os_ativos_da_propria_barbearia(ryu: Tenant, ken: Tenant) -> None:
    with tenant_context(ryu):
        corte = Service.objects.create(**CORTE)
        Service.objects.create(name="Barba", duration_minutes=20, price="25.00", is_active=False)
        guile = Professional.objects.create(display_name="Guile")
        Professional.objects.create(display_name="Dhalsim", is_active=False)
    with tenant_context(ken):
        hadouken = Service.objects.create(name="Hadouken", duration_minutes=15, price="10.00")
        blanka = Professional.objects.create(display_name="Blanka")
    publico = Api(RYU)

    servicos = publico.get(SERVICES)
    assert servicos.status_code == 200
    assert servicos.json() == [
        {
            "id": corte.pk,
            "name": "Corte",
            "duration_minutes": 30,
            "price": "35.00",
            "is_active": True,
            "professional_ids": [],
        }
    ]
    assert publico.get(PROFESSIONALS).json() == [
        {"id": guile.pk, "user": None, "display_name": "Guile", "is_active": True}
    ]
    assert publico.get(f"{SERVICES}/{hadouken.pk}").status_code == 404
    assert publico.get(f"{PROFESSIONALS}/{blanka.pk}").status_code == 404


def test_dono_de_uma_barbearia_nao_le_nem_altera_a_outra(
    dono_ken: User, ryu: Tenant, ken: Tenant
) -> None:
    with tenant_context(ryu):
        corte = Service.objects.create(**CORTE)
    dono = Api(KEN, dono_ken)

    assert ids(dono.get(SERVICES)) == []
    assert dono.get(f"{SERVICES}/{corte.pk}").status_code == 404
    assert dono.patch(f"{SERVICES}/{corte.pk}", {"price": "0.00"}).status_code == 404
    with tenant_context(ryu):
        corte.refresh_from_db()
        assert str(corte.price) == "35.00"
    assert Service.all_tenants.count() == 1


@pytest.mark.parametrize("url", [SERVICES, PROFESSIONALS])
def test_host_da_plataforma_e_404(ryu: Tenant, url: str) -> None:
    resposta = Client().get(url, HTTP_HOST="localhost")

    assert resposta.status_code == 404
    assert resposta.json()["code"] == "platform_host"


def test_model_recusa_conta_de_outro_tenant_mesmo_fora_da_api(
    ryu: Tenant, ken: Tenant, dono_ken: User
) -> None:
    from django.core.exceptions import ValidationError

    with tenant_context(ryu), pytest.raises(ValidationError, match="desta barbearia"):
        Professional.objects.create(display_name="Ken", user=dono_ken)

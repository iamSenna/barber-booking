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
        "is_restricted": False,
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


def test_servico_restrito_so_a_inativos_continua_restrito(dono_ryu: User, ryu: Tenant) -> None:
    with tenant_context(ryu):
        guile = Professional.objects.create(display_name="Guile")
        corte = Service.objects.create(**CORTE)
        corte.professionals.set([guile])
    dono = Api(RYU, dono_ryu)
    url = f"{SERVICES}/{corte.pk}"
    assert Api(RYU).get(url).json()["is_restricted"] is True

    dono.patch(f"{PROFESSIONALS}/{guile.pk}", {"is_active": False})

    # O público não vê o inativo, mas o serviço não vira "qualquer um atende".
    publico = Api(RYU).get(url).json()
    assert (publico["is_restricted"], publico["professional_ids"]) == (True, [])
    do_dono = dono.get(url).json()
    assert (do_dono["is_restricted"], do_dono["professional_ids"]) == (True, [guile.pk])
    assert dono.patch(url, {"professional_ids": []}).json()["is_restricted"] is False


def test_vinculo_com_profissional_de_outra_barbearia_nao_entra_nem_por_fora_da_api(
    ryu: Tenant, ken: Tenant
) -> None:
    from django.db import IntegrityError, transaction

    from tenants.context import TenantMismatch

    with tenant_context(ken):
        blanka = Professional.objects.create(display_name="Blanka")
    with tenant_context(ryu):
        corte = Service.objects.create(**CORTE)
        # M2M (`add()`/`set()` passam pelo bulk_create do manager da tabela de ligação)
        with pytest.raises(TenantMismatch), transaction.atomic():
            corte.professionals.add(blanka)
        # Manager sem filtro e sem checagem: o banco recusa pela FK composta com o tenant.
        with pytest.raises(IntegrityError), transaction.atomic():
            ServiceProfessional.all_tenants.bulk_create(
                [ServiceProfessional(tenant=ryu, service=corte, professional=blanka)]
            )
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


def test_nome_disputado_por_duas_requisicoes_e_400_nao_500(
    dono_ryu: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.db import models

    from catalog.models import CatalogModel

    # Simula a corrida: as duas passam pela checagem do clean() (e pela validação de
    # constraints do full_clean) e a segunda perde na constraint única do banco.
    monkeypatch.setattr(CatalogModel, "clean", models.Model.clean)
    monkeypatch.setattr(CatalogModel, "validate_constraints", lambda self, exclude=None: None)
    dono = Api(RYU, dono_ryu)
    assert dono.post(SERVICES, CORTE).status_code == 201

    repetido = dono.post(SERVICES, CORTE)

    assert repetido.status_code == 400
    assert "nome" in repetido.json()["name"][0]
    assert Service.all_tenants.count() == 1


def test_escrita_em_lote_e_update_validam_como_o_save(
    ryu: Tenant, cliente_ryu: User, barbeiro_ryu: User
) -> None:
    from django.core.exceptions import ValidationError
    from django.db import IntegrityError, transaction

    with tenant_context(ryu):
        corte = Service.objects.create(**CORTE)
        guile = Professional.objects.create(display_name="Guile", user=barbeiro_ryu)

        with pytest.raises(ValidationError, match="name"):
            Service.objects.bulk_create([Service(name="  ", duration_minutes=30, price="1.00")])
        with pytest.raises(ValidationError, match="cliente"):
            Professional.objects.bulk_create([Professional(display_name="X", user=cliente_ryu)])
        with pytest.raises(ValidationError, match="cliente"):
            Professional.objects.filter(pk=guile.pk).update(user=cliente_ryu)
        guile.user = cliente_ryu
        with pytest.raises(ValidationError, match="cliente"):
            Professional.objects.bulk_update([guile], ["user"])
        # Sem passar pelo manager do catálogo, o banco segura nome em branco ou com espaços.
        for nome in ("  ", " Corte "):
            with pytest.raises(IntegrityError), transaction.atomic():
                Service.all_tenants.filter(pk=corte.pk).update(name=nome)
        assert Service.objects.get(pk=corte.pk).name == "Corte"
        assert Professional.objects.get(pk=guile.pk).user_id == barbeiro_ryu.pk


def test_conta_ligada_a_profissional_ativo_nao_vira_cliente(
    ryu: Tenant, barbeiro_ryu: User
) -> None:
    from django.core.exceptions import ValidationError

    with tenant_context(ryu):
        guile = Professional.objects.create(display_name="Guile", user=barbeiro_ryu)
    barbeiro_ryu.role = Role.CLIENT
    with pytest.raises(ValidationError, match="profissional ativo"):
        barbeiro_ryu.save()

    with tenant_context(ryu):
        # Relido do banco: a instância acima guarda em cache o `user` com o papel não salvo.
        guile = Professional.objects.get(pk=guile.pk)
        guile.is_active = False
        guile.save()
    barbeiro_ryu.save()
    assert User.objects.get(pk=barbeiro_ryu.pk).role == Role.CLIENT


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
            "is_restricted": False,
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

    # Também na escrita (antes da permissão, que daria 403).
    escrita = Client().post(url, CORTE, content_type="application/json", HTTP_HOST="localhost")
    assert escrita.status_code == 404
    assert escrita.json()["code"] == "platform_host"


# --- admin da plataforma --------------------------------------------------------------------


@pytest.fixture
def admin_plataforma(db: None) -> User:
    return User.objects.create_superuser("+5511999990000", SENHA, name="Senna")


def test_admin_da_plataforma_edita_mas_nao_apaga(
    admin_plataforma: User, ryu: Tenant, barbeiro_ryu: User, client: Client
) -> None:
    with tenant_context(ryu):
        guile = Professional.objects.create(display_name="Guile", user=barbeiro_ryu)
        corte = Service.objects.create(**CORTE)
        corte.professionals.set([guile])
    client.force_login(admin_plataforma)
    servico = f"/admin/catalog/service/{corte.pk}/"
    profissional = f"/admin/catalog/professional/{guile.pk}/"

    # Fora de qualquer tenant (host da plataforma), o formulário abre e valida no tenant do
    # registro.
    pagina = client.get(f"{servico}change/", HTTP_HOST="localhost")
    assert pagina.status_code == 200
    assert "Guile" in pagina.content.decode()
    assert client.get(f"{profissional}change/", HTTP_HOST="localhost").status_code == 200

    editado = client.post(
        f"{servico}change/",
        {"name": "Corte ", "duration_minutes": 40, "price": "35.00", "is_active": "on"},
        HTTP_HOST="localhost",
    )
    assert editado.status_code == 302, editado.content.decode()[:2000]
    with tenant_context(ryu):
        corte.refresh_from_db()
        assert (corte.name, corte.duration_minutes) == ("Corte", 40)

    assert client.get(f"{servico}delete/", HTTP_HOST="localhost").status_code == 403
    assert client.get(f"{profissional}delete/", HTTP_HOST="localhost").status_code == 403
    assert client.get("/admin/catalog/service/add/", HTTP_HOST="localhost").status_code == 403
    assert Service.all_tenants.count() == 1


def test_model_recusa_conta_de_outro_tenant_mesmo_fora_da_api(
    ryu: Tenant, ken: Tenant, dono_ken: User
) -> None:
    from django.core.exceptions import ValidationError

    with tenant_context(ryu), pytest.raises(ValidationError, match="desta barbearia"):
        Professional.objects.create(display_name="Ken", user=dono_ken)

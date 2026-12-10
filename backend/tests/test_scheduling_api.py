"""Issue #13: API da disponibilidade. Dono mexe na agenda de todos, profissional só na própria,
cliente e anônimo não entram, nada cruza de uma barbearia para outra."""

import pytest
from django.core.cache import cache
from django.test import Client

from accounts.models import Role, User
from catalog.models import Professional
from scheduling.models import Availability, AvailabilityException
from tenants import tenant_context
from tenants.models import Tenant
from tests.support import KEN, RYU, SENHA, Api, ids

AVAILABILITIES = "/api/v1/scheduling/availabilities"
EXCEPTIONS = "/api/v1/scheduling/availability-exceptions"


@pytest.fixture(autouse=True)
def _limpa_throttle() -> None:
    cache.clear()


@pytest.fixture
def ryu(db: None) -> Tenant:
    return Tenant.objects.create(slug="ryu", name="Barbearia do Ryu")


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
def guile(ryu: Tenant, barbeiro_ryu: User) -> Professional:
    with tenant_context(ryu):
        profissional: Professional = Professional.objects.create(
            display_name="Guile", user=barbeiro_ryu
        )
        return profissional


@pytest.fixture
def zangief(ryu: Tenant) -> Professional:
    with tenant_context(ryu):
        profissional: Professional = Professional.objects.create(display_name="Zangief")
        return profissional


@pytest.fixture
def dhalsim(db: None) -> Professional:
    ken = Tenant.objects.create(slug="ken", name="Ken Cortes")
    with tenant_context(ken):
        profissional: Professional = Professional.objects.create(display_name="Dhalsim")
        return profissional


def manha(professional: Professional, weekday: int = 0) -> dict[str, object]:
    return {"professional": professional.pk, "weekday": weekday, "start": "09:00", "end": "12:00"}


# --- dono ------------------------------------------------------------------------------------


def test_dono_monta_a_semana_e_corrige(
    dono_ryu: User, guile: Professional, zangief: Professional
) -> None:
    dono = Api(RYU, dono_ryu)

    criada = dono.post(AVAILABILITIES, manha(guile))
    assert criada.status_code == 201, criada.content
    assert criada.json() == {
        "id": criada.json()["id"],
        "professional": guile.pk,
        "weekday": 0,
        "start": "09:00:00",
        "end": "12:00:00",
    }
    tarde = dono.post(AVAILABILITIES, {**manha(guile), "start": "13:00", "end": "18:00"})
    assert tarde.status_code == 201
    outro = dono.post(AVAILABILITIES, manha(zangief))
    assert outro.status_code == 201

    # Lista tudo, em ordem de profissional, dia e início; filtra por profissional.
    assert ids(dono.get(AVAILABILITIES)) == sorted(
        [criada.json()["id"], tarde.json()["id"], outro.json()["id"]],
        key=lambda i: (Availability.all_tenants.get(pk=i).professional_id, i),
    )
    assert ids(dono.get(f"{AVAILABILITIES}?professional={zangief.pk}")) == [outro.json()["id"]]
    assert dono.get(f"{AVAILABILITIES}?professional=x").status_code == 400

    url = f"{AVAILABILITIES}/{criada.json()['id']}"
    editada = dono.patch(url, {"end": "12:30"})
    assert editada.status_code == 200
    assert editada.json()["end"] == "12:30:00"
    assert dono.delete(url).status_code == 204
    assert dono.get(url).status_code == 404


@pytest.mark.parametrize(
    ("dados", "campo"),
    [
        ({"start": "12:00", "end": "09:00"}, "end"),
        ({"start": "09:07"}, "start"),
        ({"weekday": 7}, "weekday"),
        ({"start": "11:00", "end": "14:00"}, "start"),  # cruza a manhã já cadastrada
        ({"start": "09:00", "end": "10:00"}, "start"),  # mesmo início
    ],
)
def test_janela_invalida_e_400(
    dono_ryu: User, guile: Professional, dados: dict[str, object], campo: str
) -> None:
    dono = Api(RYU, dono_ryu)
    assert dono.post(AVAILABILITIES, manha(guile)).status_code == 201

    resposta = dono.post(AVAILABILITIES, {**manha(guile), **dados})
    assert resposta.status_code == 400, resposta.content
    assert campo in resposta.json()


def test_dono_fecha_o_dia_e_abre_janela_especial(dono_ryu: User, guile: Professional) -> None:
    dono = Api(RYU, dono_ryu)

    folga = dono.post(EXCEPTIONS, {"professional": guile.pk, "date": "2026-12-25", "note": "Natal"})
    assert folga.status_code == 201, folga.content
    assert folga.json() == {
        "id": folga.json()["id"],
        "professional": guile.pk,
        "date": "2026-12-25",
        "start": None,
        "end": None,
        "note": "Natal",
    }
    # Na data fechada não entra janela; na véspera, uma janela especial.
    conflito = dono.post(
        EXCEPTIONS,
        {"professional": guile.pk, "date": "2026-12-25", "start": "09:00", "end": "12:00"},
    )
    assert conflito.status_code == 400
    assert "date" in conflito.json()
    vespera = dono.post(
        EXCEPTIONS,
        {"professional": guile.pk, "date": "2026-12-24", "start": "09:00", "end": "13:00"},
    )
    assert vespera.status_code == 201, vespera.content
    so_inicio = dono.post(
        EXCEPTIONS, {"professional": guile.pk, "date": "2026-12-31", "start": "09:00"}
    )
    assert so_inicio.status_code == 400
    assert "end" in so_inicio.json()

    # Filtro por intervalo de datas (inclusive) e data inválida.
    assert ids(dono.get(f"{EXCEPTIONS}?from=2026-12-25")) == [folga.json()["id"]]
    assert ids(dono.get(f"{EXCEPTIONS}?from=2026-12-01&to=2026-12-24")) == [vespera.json()["id"]]
    assert dono.get(f"{EXCEPTIONS}?from=25/12/2026").status_code == 400

    assert dono.delete(f"{EXCEPTIONS}/{folga.json()['id']}").status_code == 204
    assert ids(dono.get(EXCEPTIONS)) == [vespera.json()["id"]]


# --- profissional ----------------------------------------------------------------------------


def test_profissional_so_mexe_na_propria_agenda(
    dono_ryu: User, barbeiro_ryu: User, guile: Professional, zangief: Professional
) -> None:
    dono = Api(RYU, dono_ryu)
    do_zangief = dono.post(AVAILABILITIES, manha(zangief)).json()["id"]

    barbeiro = Api(RYU, barbeiro_ryu)
    minha = barbeiro.post(AVAILABILITIES, manha(guile))
    assert minha.status_code == 201, minha.content
    # Vê só a sua; a do Zangief não aparece, não se edita nem se apaga (404, não 403).
    assert ids(barbeiro.get(AVAILABILITIES)) == [minha.json()["id"]]
    assert ids(barbeiro.get(f"{AVAILABILITIES}?professional={zangief.pk}")) == []
    assert barbeiro.get(f"{AVAILABILITIES}/{do_zangief}").status_code == 404
    assert barbeiro.patch(f"{AVAILABILITIES}/{do_zangief}", {"end": "13:00"}).status_code == 404
    assert barbeiro.delete(f"{AVAILABILITIES}/{do_zangief}").status_code == 404
    # Criar para outro, ou passar a sua janela para outro: 403.
    assert barbeiro.post(AVAILABILITIES, manha(zangief, weekday=1)).status_code == 403
    url = f"{AVAILABILITIES}/{minha.json()['id']}"
    assert barbeiro.patch(url, {"professional": zangief.pk}).status_code == 403
    assert barbeiro.patch(url, {"end": "12:30"}).status_code == 200

    folga = barbeiro.post(EXCEPTIONS, {"professional": guile.pk, "date": "2026-12-25"})
    assert folga.status_code == 201
    assert (
        barbeiro.post(EXCEPTIONS, {"professional": zangief.pk, "date": "2026-12-25"}).status_code
        == 403
    )


def test_conta_profissional_sem_cadastro_no_catalogo_nao_ve_nada(
    dono_ryu: User, barbeiro_ryu: User, zangief: Professional
) -> None:
    Api(RYU, dono_ryu).post(AVAILABILITIES, manha(zangief))

    barbeiro = Api(RYU, barbeiro_ryu)
    assert barbeiro.get(AVAILABILITIES).json() == []
    assert barbeiro.post(AVAILABILITIES, manha(zangief)).status_code == 403


# --- quem não entra --------------------------------------------------------------------------


def test_cliente_e_anonimo_nao_entram(cliente_ryu: User, guile: Professional) -> None:
    for api in (Api(RYU, cliente_ryu), Api(RYU)):
        assert api.get(AVAILABILITIES).status_code == 403
        assert api.post(AVAILABILITIES, manha(guile)).status_code == 403
        assert api.get(EXCEPTIONS).status_code == 403


def test_host_da_plataforma_e_404(db: None) -> None:
    resposta = Client().get(AVAILABILITIES, HTTP_HOST="localhost")
    assert resposta.status_code == 404
    assert resposta.json()["code"] == "platform_host"


def test_profissional_de_outra_barbearia_nao_existe_aqui(
    dono_ryu: User, guile: Professional, dhalsim: Professional
) -> None:
    dono = Api(RYU, dono_ryu)

    resposta = dono.post(AVAILABILITIES, manha(dhalsim))
    assert resposta.status_code == 400
    assert "professional" in resposta.json()

    # O dono do Ken não vê a agenda do Ryu.
    dono.post(AVAILABILITIES, manha(guile))
    dono_ken = User.objects.create_user(
        "+5511999990001", SENHA, tenant=dhalsim.tenant, role=Role.OWNER, name="Ken"
    )
    assert Api(KEN, dono_ken).get(AVAILABILITIES).json() == []
    with tenant_context(dhalsim.tenant):
        assert not Availability.objects.exists()
        assert not AvailabilityException.objects.exists()


def test_filtro_professional_da_agenda_recusa_digito_nao_ascii(
    dono_ryu: User, guile: Professional
) -> None:
    api = Api(RYU, dono_ryu)
    assert api.post(AVAILABILITIES, manha(guile)).status_code == 201

    assert api.get(f"{AVAILABILITIES}?professional=%C2%B2").status_code == 400
    # "0" filtra (nenhuma agenda), não vira "sem filtro": com janela gravada, a lista vem vazia.
    assert len(ids(api.get(AVAILABILITIES))) == 1
    assert ids(api.get(f"{AVAILABILITIES}?professional=0")) == []

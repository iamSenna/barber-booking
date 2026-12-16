"""Issue #40: `GET /slots/days` lista os dias com atendimento (janela na agenda), não as vagas."""

from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from catalog.models import Professional, Service
from scheduling.models import Availability, AvailabilityException
from tenants import tenant_context
from tenants.models import Tenant
from tests.support import KEN, RYU, Api

SP = ZoneInfo("America/Sao_Paulo")
URL = "/api/v1/slots/days"


@pytest.fixture
def ryu(db: None) -> Iterator[Tenant]:
    tenant = Tenant.objects.create(slug="ryu", name="Barbearia do Ryu", booking_horizon_days=14)
    with tenant_context(tenant):
        yield tenant


def semana(profissional: Professional, dias: range = range(6)) -> None:
    """9h às 12h de segunda a sábado (domingo, weekday 6, fica sem janela)."""
    for weekday in dias:
        Availability.objects.create(
            professional=profissional, weekday=weekday, start=time(9), end=time(12)
        )


@pytest.fixture
def guile(ryu: Tenant) -> Professional:
    profissional: Professional = Professional.objects.create(display_name="Guile")
    semana(profissional)
    return profissional


@pytest.fixture
def corte(ryu: Tenant) -> Service:
    servico: Service = Service.objects.create(name="Corte", duration_minutes=30, price="35.00")
    return servico


def hoje() -> date:
    return datetime.now(tz=SP).date()


def dias(resposta_json: dict[str, object]) -> list[date]:
    lista = resposta_json["days"]
    assert isinstance(lista, list)
    return [date.fromisoformat(d) for d in lista]


def consulta(corte: Service, extra: str = "") -> dict[str, object]:
    resposta = Api(RYU).get(f"{URL}?service={corte.pk}{extra}")
    assert resposta.status_code == 200, resposta.content
    corpo: dict[str, object] = resposta.json()
    return corpo


def proximo(weekday: int, depois: int = 1) -> date:
    """Primeira data com esse weekday a partir de `depois` dias à frente (dentro do horizonte)."""
    dia = hoje() + timedelta(days=depois)
    while dia.weekday() != weekday:
        dia += timedelta(days=1)
    return dia


def test_lista_so_os_dias_com_janela_no_horizonte(guile: Professional, corte: Service) -> None:
    corpo = consulta(corte)

    assert corpo["timezone"] == "America/Sao_Paulo" and corpo["horizon_days"] == 14
    lista = dias(corpo)
    esperado = [
        hoje() + timedelta(days=i) for i in range(15) if (hoje() + timedelta(days=i)).weekday() != 6
    ]
    assert lista == esperado


def test_horizonte_comeca_hoje_no_fuso_da_barbearia(ryu: Tenant, corte: Service) -> None:
    # Janela todo dia: o primeiro é hoje e o último é hoje + horizonte.
    profissional = Professional.objects.create(display_name="Ken")
    semana(profissional, range(7))
    ryu.timezone = "Pacific/Kiritimati"  # UTC+14: a data local quase sempre difere da de SP
    ryu.save()
    local = datetime.now(tz=ZoneInfo("Pacific/Kiritimati")).date()

    lista = dias(consulta(corte))

    assert lista[0] == local and lista[-1] == local + timedelta(days=14)
    assert len(lista) == 15


def test_excecao_que_fecha_o_dia_tira_da_lista(guile: Professional, corte: Service) -> None:
    dia = proximo(2)  # uma quarta
    AvailabilityException.objects.create(professional=guile, date=dia)

    lista = dias(consulta(corte))

    assert dia not in lista
    # Só esse dia sai: o resto da semana segue.
    assert proximo(3) in lista


def test_excecao_com_janela_especial_inclui_dia_sem_agenda(
    guile: Professional, corte: Service
) -> None:
    domingo = proximo(6)
    AvailabilityException.objects.create(
        professional=guile, date=domingo, start=time(10), end=time(12)
    )

    assert domingo in dias(consulta(corte))


def test_professional_restringe(ryu: Tenant, guile: Professional, corte: Service) -> None:
    ken = Professional.objects.create(display_name="Ken")
    Availability.objects.create(professional=ken, weekday=6, start=time(9), end=time(12))
    domingo = proximo(6)

    assert domingo in dias(consulta(corte))
    assert domingo not in dias(consulta(corte, f"&professional={guile.pk}"))
    so_ken = dias(consulta(corte, f"&professional={ken.pk}"))
    assert so_ken and {d.weekday() for d in so_ken} == {6}


def test_servico_restrito_considera_so_quem_atende(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    ken = Professional.objects.create(display_name="Ken")
    Availability.objects.create(professional=ken, weekday=6, start=time(9), end=time(12))
    corte.professionals.set([guile])

    assert proximo(6) not in dias(consulta(corte))
    # Ken não atende o serviço restrito: 400 mesmo com a agenda dele aberta.
    resposta = Api(RYU).get(f"{URL}?service={corte.pk}&professional={ken.pk}")
    assert resposta.status_code == 400 and "professional" in resposta.json()


def test_nao_calcula_vaga(guile: Professional, corte: Service) -> None:
    # Serviço que não cabe na janela de 3 h: o dia continua listado (é "há atendimento").
    longo = Service.objects.create(name="Longo", duration_minutes=240, price="90.00")

    assert dias(consulta(longo)) == dias(consulta(corte))


def test_profissional_inativo_nao_conta(ryu: Tenant, guile: Professional, corte: Service) -> None:
    ken = Professional.objects.create(display_name="Ken", is_active=False)
    Availability.objects.create(professional=ken, weekday=6, start=time(9), end=time(12))

    assert proximo(6) not in dias(consulta(corte))


def test_zero_nao_e_ausente(guile: Professional, corte: Service) -> None:
    resposta = Api(RYU).get(f"{URL}?service={corte.pk}&professional=0")

    assert resposta.status_code == 400 and "professional" in resposta.json()


@pytest.mark.parametrize(
    ("query", "campo"),
    [
        ("", "service"),
        ("service=x", "service"),
        ("service=%C2%B2", "service"),
        ("service={inativo}", "service"),
        ("service={corte}&professional=abc", "professional"),
        ("service={corte}&professional=%C2%B2", "professional"),
    ],
)
def test_recusa_parametros_errados(ryu: Tenant, corte: Service, query: str, campo: str) -> None:
    inativo = Service.objects.create(
        name="Antigo", duration_minutes=30, price="10.00", is_active=False
    )
    resposta = Api(RYU).get(f"{URL}?" + query.format(corte=corte.pk, inativo=inativo.pk))

    assert resposta.status_code == 400
    assert set(resposta.json()) == {campo}


def test_nao_cruza_barbearias_e_host_da_plataforma(ryu: Tenant, corte: Service) -> None:
    ken = Tenant.objects.create(slug="ken", name="Ken")
    with tenant_context(ken):
        assert Api(KEN).get(f"{URL}?service={corte.pk}").status_code == 400

    resposta = Api("localhost").get(f"{URL}?service={corte.pk}")
    assert resposta.status_code == 404 and resposta.json()["code"] == "platform_host"


@pytest.mark.parametrize("horizonte", [1, 30])
def test_ultimo_dia_igual_nos_dois_endpoints(ryu: Tenant, corte: Service, horizonte: int) -> None:
    ryu.booking_horizon_days = horizonte
    ryu.save()
    semana(Professional.objects.create(display_name="Ken"), range(7))
    ultimo = hoje() + timedelta(days=horizonte)
    lista = dias(consulta(corte))
    assert lista[-1] == ultimo and len(lista) == horizonte + 1
    url = f"/api/v1/slots?service={corte.pk}&day="
    assert Api(RYU).get(url + ultimo.isoformat()).json()["slots"]
    assert not Api(RYU).get(url + (ultimo + timedelta(days=1)).isoformat()).json()["slots"]

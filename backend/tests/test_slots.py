"""Issue #15: horários livres no fuso da barbearia, pela disponibilidade (#13) menos as
reservas ativas (#14), fatiados pela duração do serviço."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.db import transaction

from accounts.models import User
from catalog.models import Professional, Service
from scheduling.models import Availability, Booking, BookingSource, BookingStatus
from scheduling.selectors import Slot, horarios_livres
from tenants import tenant_context
from tenants.models import Tenant
from tests.support import KEN, RYU, SENHA, Api

SEGUNDA = date(2026, 12, 7)
SP = ZoneInfo("America/Sao_Paulo")


def utc(hora: str, dia: date = SEGUNDA) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hora), tzinfo=UTC)


def slot(inicio: str, fim: str, dia: date = SEGUNDA) -> Slot:
    return Slot(utc(inicio, dia), utc(fim, dia))


# 8h em São Paulo da segunda: dá antecedência de 1 h para a janela das 9h.
AGORA = datetime(2026, 12, 7, 8, tzinfo=SP)


@pytest.fixture
def ryu(db: None) -> Iterator[Tenant]:
    tenant = Tenant.objects.create(slug="ryu", name="Barbearia do Ryu")
    with tenant_context(tenant):
        yield tenant


@pytest.fixture
def guile(ryu: Tenant) -> Professional:
    profissional: Professional = Professional.objects.create(display_name="Guile")
    # 9h às 12h local: três horas de janela.
    Availability.objects.create(
        professional=profissional, weekday=SEGUNDA.weekday(), start=time(9), end=time(12)
    )
    return profissional


@pytest.fixture
def corte(ryu: Tenant) -> Service:
    servico: Service = Service.objects.create(name="Corte", duration_minutes=30, price="35.00")
    return servico


@pytest.fixture
def corte_e_barba(ryu: Tenant) -> Service:
    servico: Service = Service.objects.create(
        name="Corte e barba", duration_minutes=45, price="60.00"
    )
    return servico


@pytest.fixture
def chun_li(ryu: Tenant) -> User:
    return User.objects.create_user("+5511999990003", SENHA, tenant=ryu, name="Chun-Li")


def reservar(
    professional: Professional,
    customer: User,
    service: Service,
    inicio: str,
    fim: str,
    status: str = BookingStatus.CONFIRMED,
) -> Booking:
    reserva: Booking = Booking.objects.create(
        professional=professional,
        customer=customer,
        service=service,
        slot=(utc(inicio), utc(fim)),
        status=status,
        source=BookingSource.LINK,
    )
    return reserva


# --- selector --------------------------------------------------------------------------------


def test_servico_so_entra_onde_a_duracao_inteira_cabe(
    guile: Professional, corte_e_barba: Service
) -> None:
    livres = horarios_livres(guile, corte_e_barba, SEGUNDA, agora=AGORA)

    # Janela 12:00Z–15:00Z, passo de 15 min, 45 min: o último começa 14:15Z e termina 15:00Z;
    # nenhum termina depois da janela.
    assert livres[0] == slot("12:00", "12:45")
    assert livres[-1] == slot("14:15", "15:00")
    assert len(livres) == 10
    assert all(s.fim <= utc("15:00") for s in livres)


def test_horario_reservado_some_e_o_cancelado_nao(
    guile: Professional, corte: Service, chun_li: User
) -> None:
    reservar(guile, chun_li, corte, "13:00", "13:30")
    reservar(guile, chun_li, corte, "14:00", "14:30", status=BookingStatus.CANCELLED)

    livres = horarios_livres(guile, corte, SEGUNDA, agora=AGORA)

    inicios = [s.inicio for s in livres]
    # Tudo que cruza 13:00–13:30 sai (12:45 terminaria 13:15); encostar pode.
    assert utc("12:45") not in inicios and utc("13:00") not in inicios
    assert utc("13:15") not in inicios
    assert utc("12:30") in inicios and utc("13:30") in inicios
    # Cancelada libera.
    assert utc("14:00") in inicios


def test_aguardando_pagamento_tambem_ocupa(
    guile: Professional, corte: Service, chun_li: User
) -> None:
    reservar(guile, chun_li, corte, "12:00", "12:30", status=BookingStatus.PENDING_PAYMENT)

    livres = horarios_livres(guile, corte, SEGUNDA, agora=AGORA)

    assert livres[0] == slot("12:30", "13:00")


def test_reserva_fora_da_grade_tira_todos_os_passos_que_cruza(
    guile: Professional, corte: Service, chun_li: User
) -> None:
    # Marcada pelo painel às 12:20Z–12:50Z: 12:00, 12:15, 12:30 e 12:45 cruzam; 13:00 não.
    reservar(guile, chun_li, corte, "12:20", "12:50")

    livres = horarios_livres(guile, corte, SEGUNDA, agora=AGORA)

    assert livres[0] == slot("13:00", "13:30")


def test_antecedencia_minima_corta_o_comeco_do_dia(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    # Às 9h20 local com 60 min de antecedência: o primeiro horário é 10h30 local (13:30Z).
    agora = datetime(2026, 12, 7, 9, 20, tzinfo=SP)

    livres = horarios_livres(guile, corte, SEGUNDA, agora=agora)

    assert livres[0] == slot("13:30", "14:00")

    ryu.booking_min_notice_minutes = 0
    ryu.save()
    guile.refresh_from_db()
    assert horarios_livres(guile, corte, SEGUNDA, agora=agora)[0] == slot("12:30", "13:00")


def test_passado_e_fora_do_horizonte_nao_tem_horario(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    assert horarios_livres(guile, corte, SEGUNDA, agora=AGORA + timedelta(days=1)) == []
    # Horizonte padrão de 30 dias: 30 dias à frente ainda entra, 31 não.
    assert horarios_livres(guile, corte, SEGUNDA, agora=AGORA - timedelta(days=30)) != []
    assert horarios_livres(guile, corte, SEGUNDA, agora=AGORA - timedelta(days=31)) == []


def test_dia_fechado_nao_tem_horario(guile: Professional, corte: Service) -> None:
    # Terça não tem semana padrão.
    assert horarios_livres(guile, corte, SEGUNDA + timedelta(days=1), agora=AGORA) == []


@pytest.mark.django_db
def test_virada_do_horario_de_verao_pula_a_hora_que_nao_existe() -> None:
    # Nova York, 8 de março de 2026: às 2h os relógios vão para 3h. Janela 0h–6h local tem
    # 5 horas reais; serviço de 60 min de hora em hora dá 5 horários, e nenhum começa às 2h.
    ny = ZoneInfo("America/New_York")
    dia = date(2026, 3, 8)
    tenant = Tenant.objects.create(slug="ken", name="Ken", timezone="America/New_York")
    with tenant_context(tenant):
        dhalsim = Professional.objects.create(display_name="Dhalsim")
        Availability.objects.create(
            professional=dhalsim, weekday=dia.weekday(), start=time(0), end=time(6)
        )
        servico = Service.objects.create(name="Corte", duration_minutes=60, price="40.00")
        agora = datetime(2026, 3, 7, 12, tzinfo=ny)

        livres = horarios_livres(dhalsim, servico, dia, agora=agora, passo=timedelta(hours=1))

    locais = [s.inicio.astimezone(ny).strftime("%H:%M%z") for s in livres]
    assert locais == ["00:00-0500", "01:00-0500", "03:00-0400", "04:00-0400", "05:00-0400"]
    assert all(s.fim - s.inicio == timedelta(hours=1) for s in livres)


# --- API ------------------------------------------------------------------------------------


def test_slots_e_publico_e_responde_no_fuso_da_barbearia(
    guile: Professional, corte: Service
) -> None:
    # Dia futuro para não depender do relógio: a semana padrão vale para toda segunda.
    dia = proxima_segunda()

    resposta = Api(RYU).get(f"/api/v1/slots?service={corte.pk}&day={dia}")

    assert resposta.status_code == 200, resposta.content
    corpo = resposta.json()
    assert corpo["day"] == dia.isoformat()
    assert corpo["timezone"] == "America/Sao_Paulo" and corpo["step_minutes"] == 15
    primeiro = corpo["slots"][0]
    assert primeiro == {
        "start": f"{dia}T09:00:00-03:00",
        "end": f"{dia}T09:30:00-03:00",
        "professional": guile.pk,
    }
    # 9h–12h de 15 em 15 min com 30 min de serviço: 9:00 até 11:30.
    assert len(corpo["slots"]) == 11


def test_slots_sem_profissional_junta_quem_atende_o_servico(
    ryu: Tenant, guile: Professional, corte: Service, corte_e_barba: Service
) -> None:
    ken_m = Professional.objects.create(display_name="Ken")
    Availability.objects.create(
        professional=ken_m, weekday=SEGUNDA.weekday(), start=time(9), end=time(10)
    )
    inativo = Professional.objects.create(display_name="Sagat", is_active=False)
    Availability.objects.create(
        professional=inativo, weekday=SEGUNDA.weekday(), start=time(9), end=time(10)
    )
    # Barba só com o Guile.
    corte_e_barba.professionals.set([guile])
    dia = proxima_segunda()
    api = Api(RYU)

    todos = api.get(f"/api/v1/slots?service={corte.pk}&day={dia}").json()["slots"]
    assert {s["professional"] for s in todos} == {guile.pk, ken_m.pk}
    assert todos[0]["professional"] == guile.pk and todos[1]["professional"] == ken_m.pk
    assert [s["start"][11:16] for s in todos[:3]] == ["09:00", "09:00", "09:15"]

    so_guile = api.get(f"/api/v1/slots?service={corte_e_barba.pk}&day={dia}").json()["slots"]
    assert {s["professional"] for s in so_guile} == {guile.pk}

    um = api.get(f"/api/v1/slots?service={corte.pk}&day={dia}&professional={ken_m.pk}")
    assert {s["professional"] for s in um.json()["slots"]} == {ken_m.pk}

    barba = f"/api/v1/slots?service={corte_e_barba.pk}&day={dia}"
    errado = api.get(f"{barba}&professional={ken_m.pk}")
    assert errado.status_code == 400 and "professional" in errado.json()
    assert (
        api.get(f"/api/v1/slots?service={corte.pk}&day={dia}&professional={inativo.pk}").status_code
        == 400
    )


@pytest.mark.parametrize(
    ("query", "campo"),
    [
        ("day=2026-12-07", "service"),
        ("service=x&day=2026-12-07", "service"),
        ("service={corte}", "day"),
        ("service={corte}&day=07/12/2026", "day"),
        ("service={corte}&day=2026-12-07&professional=abc", "professional"),
        ("service={inativo}&day=2026-12-07", "service"),
    ],
)
def test_slots_recusa_parametros_errados(
    ryu: Tenant, corte: Service, query: str, campo: str
) -> None:
    inativo = Service.objects.create(
        name="Antigo", duration_minutes=30, price="10.00", is_active=False
    )
    resposta = Api(RYU).get("/api/v1/slots?" + query.format(corte=corte.pk, inativo=inativo.pk))

    assert resposta.status_code == 400
    assert set(resposta.json()) == {campo}


def test_slots_nao_cruza_barbearias(ryu: Tenant, guile: Professional, corte: Service) -> None:
    ken = Tenant.objects.create(slug="ken", name="Ken")
    with tenant_context(ken):
        barba: Service = Service.objects.create(name="Barba", duration_minutes=20, price="20.00")

    # Serviço do Ryu pedido no host do Ken: não existe lá.
    assert Api(KEN).get(f"/api/v1/slots?service={corte.pk}&day={SEGUNDA}").status_code == 400
    # Profissional do Ryu com serviço do Ken: idem.
    with tenant_context(ken):
        resposta = Api(KEN).get(
            f"/api/v1/slots?service={barba.pk}&day={SEGUNDA}&professional={guile.pk}"
        )
    assert resposta.status_code == 400 and "professional" in resposta.json()


def test_slots_no_host_da_plataforma_e_404(ryu: Tenant, corte: Service) -> None:
    resposta = Api("localhost").get(f"/api/v1/slots?service={corte.pk}&day={SEGUNDA}")

    assert resposta.status_code == 404
    assert resposta.json()["code"] == "platform_host"


# --- Tenant ---------------------------------------------------------------------------------


@pytest.mark.django_db
def test_regras_de_reserva_do_tenant_tem_limite() -> None:
    from django.core.exceptions import ValidationError
    from django.db import IntegrityError

    with pytest.raises(ValidationError) as erro:
        Tenant.objects.create(slug="a1", name="A", booking_horizon_days=0)
    assert "booking_horizon_days" in erro.value.message_dict
    with pytest.raises(ValidationError) as erro:
        Tenant.objects.create(slug="a2", name="A", booking_min_notice_minutes=7 * 24 * 60 + 1)
    assert "booking_min_notice_minutes" in erro.value.message_dict
    # Por fora do save(), o banco segura.
    with pytest.raises(IntegrityError), transaction.atomic():
        Tenant.objects.bulk_create([Tenant(slug="a3", name="A", booking_horizon_days=400)])


def proxima_segunda() -> date:
    hoje = datetime.now(tz=SP).date()
    # Pelo menos 1 dia à frente (antecedência de 1 h nunca corta) e dentro dos 30 dias.
    dias = (7 - hoje.weekday()) % 7 or 7
    return hoje + timedelta(days=dias)

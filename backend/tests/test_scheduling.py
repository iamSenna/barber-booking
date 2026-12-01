"""Issue #13: semana padrão e exceções por profissional; `janelas_do_dia` em UTC no fuso da
barbearia, inclusive onde há horário de verão."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, time

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from accounts.models import Role, User
from catalog.models import Professional
from scheduling.models import Availability, AvailabilityException, Weekday
from scheduling.selectors import Janela, janelas_do_dia
from tenants import tenant_context
from tenants.context import TenantMismatch
from tenants.models import Tenant

SEGUNDA = date(2026, 12, 7)  # segunda-feira
TERCA = date(2026, 12, 8)


def utc(dia: date, hora: str) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hora), tzinfo=UTC)


@pytest.fixture
def ryu(db: None) -> Iterator[Tenant]:
    tenant = Tenant.objects.create(slug="ryu", name="Barbearia do Ryu")
    with tenant_context(tenant):
        yield tenant


@pytest.fixture
def guile(ryu: Tenant) -> Professional:
    conta = User.objects.create_user(
        "+5511999990002", "senha-forte-2026", tenant=ryu, role=Role.PROFESSIONAL, name="Guile"
    )
    profissional: Professional = Professional.objects.create(display_name="Guile", user=conta)
    return profissional


def semana_com_almoco(professional: Professional, weekday: int = Weekday.MONDAY) -> None:
    Availability.objects.create(
        professional=professional, weekday=weekday, start=time(9), end=time(12)
    )
    Availability.objects.create(
        professional=professional, weekday=weekday, start=time(13), end=time(18)
    )


# --- selector --------------------------------------------------------------------------------


def test_semana_padrao_com_almoco_vira_duas_janelas_em_utc(guile: Professional) -> None:
    semana_com_almoco(guile)

    # São Paulo é UTC-3 o ano inteiro.
    assert janelas_do_dia(guile, SEGUNDA) == [
        Janela(utc(SEGUNDA, "12:00"), utc(SEGUNDA, "15:00")),
        Janela(utc(SEGUNDA, "16:00"), utc(SEGUNDA, "21:00")),
    ]
    # Terça não tem linha: não atende.
    assert janelas_do_dia(guile, TERCA) == []


def test_excecao_fecha_o_dia(guile: Professional) -> None:
    semana_com_almoco(guile)
    AvailabilityException.objects.create(professional=guile, date=SEGUNDA, note="folga")

    assert janelas_do_dia(guile, SEGUNDA) == []
    # Só aquela data; a segunda seguinte continua normal.
    assert len(janelas_do_dia(guile, date(2026, 12, 14))) == 2


def test_excecao_com_janela_substitui_a_semana_padrao(guile: Professional) -> None:
    semana_com_almoco(guile)
    AvailabilityException.objects.create(
        professional=guile, date=SEGUNDA, start=time(10), end=time(14), note="véspera"
    )
    # Duas janelas especiais na mesma data também podem (meio expediente com almoço).
    AvailabilityException.objects.create(
        professional=guile, date=TERCA, start=time(8), end=time(10)
    )
    AvailabilityException.objects.create(
        professional=guile, date=TERCA, start=time(11), end=time(12)
    )

    assert janelas_do_dia(guile, SEGUNDA) == [Janela(utc(SEGUNDA, "13:00"), utc(SEGUNDA, "17:00"))]
    assert janelas_do_dia(guile, TERCA) == [
        Janela(utc(TERCA, "11:00"), utc(TERCA, "13:00")),
        Janela(utc(TERCA, "14:00"), utc(TERCA, "15:00")),
    ]


@pytest.fixture
def ny(db: None) -> Iterator[Professional]:
    tenant = Tenant.objects.create(slug="ny", name="Brooklyn Cuts", timezone="America/New_York")
    with tenant_context(tenant):
        yield Professional.objects.create(display_name="Ken")


def test_fuso_com_horario_de_verao_muda_o_offset_conforme_a_data(ny: Professional) -> None:
    for weekday in Weekday:
        Availability.objects.create(professional=ny, weekday=weekday, start=time(9), end=time(17))

    janeiro = date(2026, 1, 15)  # EST, UTC-5
    julho = date(2026, 7, 15)  # EDT, UTC-4
    assert janelas_do_dia(ny, janeiro) == [Janela(utc(janeiro, "14:00"), utc(janeiro, "22:00"))]
    assert janelas_do_dia(ny, julho) == [Janela(utc(julho, "13:00"), utc(julho, "21:00"))]


def test_na_virada_do_horario_de_verao_vale_o_relogio_da_parede(ny: Professional) -> None:
    adianta = date(2026, 3, 8)  # domingo: 02:00 EST vira 03:00 EDT
    atrasa = date(2026, 11, 1)  # domingo: 02:00 EDT vira 01:00 EST
    for dia in (adianta, atrasa):
        AvailabilityException.objects.create(professional=ny, date=dia, start=time(1), end=time(4))

    # 01:00 EST = 06:00Z; 04:00 EDT = 08:00Z: a janela "1h às 4h" dura 2 h reais.
    assert janelas_do_dia(ny, adianta) == [Janela(utc(adianta, "06:00"), utc(adianta, "08:00"))]
    # 01:00 EDT (primeira ocorrência) = 05:00Z; 04:00 EST = 09:00Z: dura 4 h reais.
    assert janelas_do_dia(ny, atrasa) == [Janela(utc(atrasa, "05:00"), utc(atrasa, "09:00"))]


# --- validação -------------------------------------------------------------------------------


def janela(professional: Professional, start: str, end: str, weekday: int = 0) -> Availability:
    return Availability(
        professional=professional,
        weekday=weekday,
        start=time.fromisoformat(start),
        end=time.fromisoformat(end),
    )


def test_janela_precisa_de_fim_depois_do_inicio_e_passo_de_5_min(guile: Professional) -> None:
    with pytest.raises(ValidationError) as erro:
        janela(guile, "12:00", "12:00").save()
    assert "end" in erro.value.message_dict

    with pytest.raises(ValidationError) as erro:
        janela(guile, "09:07", "12:00").save()
    assert "start" in erro.value.message_dict

    with pytest.raises(ValidationError):
        Availability(professional=guile, weekday=7, start=time(9), end=time(12)).save()


def test_janelas_do_mesmo_dia_nao_se_cruzam_mas_podem_encostar(guile: Professional) -> None:
    semana_com_almoco(guile)

    with pytest.raises(ValidationError) as erro:
        janela(guile, "11:00", "13:30").save()
    assert "start" in erro.value.message_dict
    # Encostar (18:00 → 18:00) não é cruzar; outro dia da semana também não.
    janela(guile, "18:00", "20:00").save()
    janela(guile, "11:00", "13:30", weekday=Weekday.TUESDAY).save()
    # Editar uma janela não a compara consigo mesma.
    primeira = Availability.objects.get(professional=guile, weekday=0, start=time(9))
    primeira.end = time(11, 30)
    primeira.save()


def test_excecao_fechada_nao_convive_com_janela_na_mesma_data(guile: Professional) -> None:
    AvailabilityException.objects.create(professional=guile, date=SEGUNDA)

    with pytest.raises(ValidationError) as erro:
        AvailabilityException(professional=guile, date=SEGUNDA, start=time(9), end=time(12)).save()
    assert "date" in erro.value.message_dict
    # Nem dois "fechado" na mesma data.
    with pytest.raises(ValidationError):
        AvailabilityException(professional=guile, date=SEGUNDA).save()

    AvailabilityException.objects.create(
        professional=guile, date=TERCA, start=time(9), end=time(12)
    )
    with pytest.raises(ValidationError) as erro:
        AvailabilityException(professional=guile, date=TERCA).save()
    assert "date" in erro.value.message_dict
    # Só início, sem fim, não é janela nem "fechado".
    with pytest.raises(ValidationError) as erro:
        AvailabilityException(professional=guile, date=TERCA, start=time(14)).save()
    assert "end" in erro.value.message_dict


def test_escrita_em_lote_valida_como_o_save(guile: Professional) -> None:
    with pytest.raises(ValidationError):
        Availability.objects.bulk_create([janela(guile, "12:00", "09:00")])
    with pytest.raises(ValidationError):
        AvailabilityException.objects.bulk_create(
            [
                AvailabilityException(
                    professional=guile, date=SEGUNDA, start=time(9, 1), end=time(12)
                )
            ]
        )
    # O banco também recusa, por fora do manager (bulk_create do manager cru não valida).
    with pytest.raises(IntegrityError), transaction.atomic():
        Availability.all_tenants.bulk_create(
            [
                Availability(
                    tenant=guile.tenant, professional=guile, weekday=0, start=time(12), end=time(9)
                )
            ]
        )


def test_agenda_nao_cruza_barbearia(guile: Professional) -> None:
    ken = Tenant.objects.create(slug="ken", name="Ken Cortes")
    with tenant_context(ken):
        dhalsim = Professional.objects.create(display_name="Dhalsim")

    # No tenant do Ryu, o profissional do Ken não entra nem pelo save nem em lote…
    with pytest.raises(TenantMismatch):
        janela(dhalsim, "09:00", "12:00").save()
    with pytest.raises(TenantMismatch):
        Availability.objects.bulk_create([janela(dhalsim, "09:00", "12:00")])
    # …e o banco recusa por fora do manager (FK composta da migration 0002).
    with pytest.raises(IntegrityError), transaction.atomic():
        Availability.all_tenants.bulk_create(
            [
                Availability(
                    tenant=guile.tenant,
                    professional=dhalsim,
                    weekday=0,
                    start=time(9),
                    end=time(12),
                )
            ]
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        AvailabilityException.all_tenants.bulk_create(
            [AvailabilityException(tenant=guile.tenant, professional=dhalsim, date=SEGUNDA)]
        )

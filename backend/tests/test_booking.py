"""Issue #14: reserva com `tstzrange` e constraint de exclusão. Duas reservas ativas no mesmo
horário do mesmo profissional: uma falha no banco, inclusive em transações simultâneas."""

import threading
import time as clock
from collections.abc import Iterator
from datetime import UTC, date, datetime, time
from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction

from accounts.models import User
from catalog.models import Professional, Service
from scheduling.exceptions import HorarioIndisponivel
from scheduling.models import Booking, BookingSource, BookingStatus, DateTimeTZRange
from tenants import tenant_context
from tenants.context import TenantMismatch
from tenants.models import Tenant

DIA = date(2026, 12, 7)


def utc(hora: str, dia: date = DIA) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hora), tzinfo=UTC)


def slot(inicio: str, fim: str) -> DateTimeTZRange:
    return DateTimeTZRange(utc(inicio), utc(fim), "[)")


@pytest.fixture
def ryu(db: None) -> Iterator[Tenant]:
    tenant = Tenant.objects.create(slug="ryu", name="Barbearia do Ryu")
    with tenant_context(tenant):
        yield tenant


@pytest.fixture
def guile(ryu: Tenant) -> Professional:
    profissional: Professional = Professional.objects.create(display_name="Guile")
    return profissional


@pytest.fixture
def chun_li(ryu: Tenant) -> User:
    return User.objects.create_user(
        "+5511999990003", "senha-forte-2026", tenant=ryu, name="Chun-Li"
    )


@pytest.fixture
def corte(ryu: Tenant) -> Service:
    servico: Service = Service.objects.create(name="Corte", duration_minutes=30, price="35.00")
    return servico


@pytest.fixture
def ken() -> dict[str, Any]:
    """Outra barbearia, com profissional, cliente e serviço próprios."""
    tenant = Tenant.objects.create(slug="ken", name="Barbearia do Ken")
    with tenant_context(tenant):
        return {
            "tenant": tenant,
            "professional": Professional.objects.create(display_name="Dhalsim"),
            "customer": User.objects.create_user(
                "+5511999990004", "senha-forte-2026", tenant=tenant
            ),
            "service": Service.objects.create(name="Barba", duration_minutes=20, price="25.00"),
        }


def reservar(
    guile: Professional, chun_li: User, corte: Service, inicio: str, fim: str, **extra: Any
) -> Booking:
    dados: dict[str, Any] = {
        "professional": guile,
        "customer": chun_li,
        "service": corte,
        "slot": slot(inicio, fim),
        "source": BookingSource.LINK,
    }
    dados.update(extra)
    reserva: Booking = Booking.objects.create(**dados)
    return reserva


# --- gravação --------------------------------------------------------------------------------


def test_reserva_grava_o_slot_fechado_no_inicio_e_aberto_no_fim(
    guile: Professional, chun_li: User, corte: Service
) -> None:
    # Também aceita uma tupla (inicio, fim), como o form do admin manda.
    reserva = reservar(guile, chun_li, corte, "12:00", "12:30", slot=(utc("12:00"), utc("12:30")))
    reserva.refresh_from_db()

    assert reserva.slot == slot("12:00", "12:30")
    assert (reserva.slot.lower_inc, reserva.slot.upper_inc) == (True, False)
    assert reserva.status == BookingStatus.CONFIRMED
    assert reserva.is_active
    assert str(reserva) == f"{guile.pk} 2026-12-07 12:00Z confirmed"


@pytest.mark.parametrize(
    "valor",
    [
        pytest.param(None, id="vazio"),
        pytest.param((utc("12:30"), utc("12:00")), id="fim antes do inicio"),
        pytest.param((utc("12:00"), utc("12:00")), id="fim igual ao inicio"),
        pytest.param((utc("12:00"), None), id="sem fim"),
        pytest.param((datetime(2026, 12, 7, 12), datetime(2026, 12, 7, 13)), id="sem fuso"),
        pytest.param(DateTimeTZRange(empty=True), id="range vazio"),
    ],
)
def test_slot_invalido_e_erro_no_campo(
    guile: Professional, chun_li: User, corte: Service, valor: Any
) -> None:
    with pytest.raises(ValidationError) as erro:
        reservar(guile, chun_li, corte, "12:00", "12:30", slot=valor)
    assert set(erro.value.message_dict) == {"slot"}


def test_banco_recusa_slot_com_bordas_erradas(
    guile: Professional, chun_li: User, corte: Service
) -> None:
    # Pelo manager cru, sem validação: a check constraint segura.
    with pytest.raises(IntegrityError), transaction.atomic():
        Booking.all_tenants.bulk_create(
            [
                Booking(
                    tenant=guile.tenant,
                    professional=guile,
                    customer=chun_li,
                    service=corte,
                    slot=DateTimeTZRange(utc("12:00"), utc("12:30"), "(]"),
                    source=BookingSource.LINK,
                )
            ]
        )


# --- conflito ------------------------------------------------------------------------------


def test_mesmo_horario_do_mesmo_profissional_e_horario_indisponivel(
    guile: Professional, chun_li: User, corte: Service
) -> None:
    reservar(guile, chun_li, corte, "12:00", "12:30")

    with pytest.raises(HorarioIndisponivel):
        reservar(guile, chun_li, corte, "12:00", "12:30")
    with pytest.raises(HorarioIndisponivel):
        reservar(guile, chun_li, corte, "12:15", "12:45")
    with pytest.raises(HorarioIndisponivel):
        reservar(guile, chun_li, corte, "11:00", "13:00")

    # O erro vem de um savepoint: a transação de fora continua útil (o teste roda numa).
    encosta = reservar(guile, chun_li, corte, "12:30", "13:00")
    assert encosta.pk is not None

    # Outro profissional no mesmo horário: sem problema.
    ryu_mesmo = Professional.objects.create(display_name="Ryu")
    reservar(ryu_mesmo, chun_li, corte, "12:00", "12:30")

    assert Booking.objects.count() == 3


def test_cancelada_libera_o_horario(guile: Professional, chun_li: User, corte: Service) -> None:
    primeira = reservar(guile, chun_li, corte, "12:00", "12:30")
    primeira.status = BookingStatus.CANCELLED
    primeira.save()

    segunda = reservar(guile, chun_li, corte, "12:00", "12:30")

    # Reativar a cancelada, por save() ou por update(), esbarra na segunda.
    primeira.status = BookingStatus.CONFIRMED
    with pytest.raises(HorarioIndisponivel):
        primeira.save()
    with pytest.raises(HorarioIndisponivel):
        Booking.objects.filter(pk=primeira.pk).update(status=BookingStatus.PENDING_PAYMENT)
    primeira.refresh_from_db()
    assert primeira.status == BookingStatus.CANCELLED

    # Aguardando sinal ocupa o horário; atendida e falta não.
    segunda.status = BookingStatus.PENDING_PAYMENT
    segunda.save()
    with pytest.raises(HorarioIndisponivel):
        reservar(guile, chun_li, corte, "12:00", "12:30")
    for livre in (BookingStatus.DONE, BookingStatus.NO_SHOW):
        segunda.status = livre
        segunda.save()
        terceira = reservar(guile, chun_li, corte, "12:00", "12:30")
        terceira.status = BookingStatus.CANCELLED
        terceira.save()


def test_escrita_em_lote_tambem_traduz_o_conflito(
    guile: Professional, chun_li: User, corte: Service
) -> None:
    reservar(guile, chun_li, corte, "12:00", "12:30")
    nova = Booking(
        professional=guile,
        customer=chun_li,
        service=corte,
        slot=slot("12:00", "12:30"),
        source=BookingSource.PANEL,
    )
    with pytest.raises(HorarioIndisponivel):
        Booking.objects.bulk_create([nova])
    assert Booking.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_duas_transacoes_simultaneas_no_mesmo_slot_so_uma_confirma(
    guile: Professional, chun_li: User, corte: Service
) -> None:
    """A primeira grava e segura a transação; a segunda fica esperando no banco (a constraint
    de exclusão tranca o horário) e, quando a primeira confirma, cai em HorarioIndisponivel."""
    tenant = guile.tenant
    primeira_gravou = threading.Event()
    pode_confirmar = threading.Event()
    resultado: dict[str, Any] = {}

    def reservar_em_thread(nome: str, segura: bool) -> None:
        try:
            with tenant_context(tenant), transaction.atomic():
                Booking.objects.create(
                    professional=guile,
                    customer=chun_li,
                    service=corte,
                    slot=slot("12:00", "12:30"),
                    source=BookingSource.WHATSAPP,
                )
                if segura:
                    primeira_gravou.set()
                    assert pode_confirmar.wait(timeout=10)
            resultado[nome] = "confirmada"
        except HorarioIndisponivel:
            resultado[nome] = "indisponivel"
        except Exception as erro:  # noqa: BLE001 - o teste reporta o que vier
            resultado[nome] = erro
        finally:
            connection.close()

    primeira = threading.Thread(target=reservar_em_thread, args=("primeira", True))
    segunda = threading.Thread(target=reservar_em_thread, args=("segunda", False))
    primeira.start()
    assert primeira_gravou.wait(timeout=10)
    segunda.start()
    clock.sleep(0.5)
    # A segunda não terminou: está presa no INSERT, esperando a primeira decidir.
    assert segunda.is_alive()
    assert "segunda" not in resultado

    pode_confirmar.set()
    primeira.join(timeout=10)
    segunda.join(timeout=10)

    assert resultado == {"primeira": "confirmada", "segunda": "indisponivel"}
    with tenant_context(tenant):
        assert Booking.objects.filter(status=BookingStatus.CONFIRMED).count() == 1


# --- isolamento entre barbearias ----------------------------------------------------------------


def test_reserva_nao_cruza_barbearia(
    guile: Professional, chun_li: User, corte: Service, ken: dict[str, Any]
) -> None:
    # Pelo manager: profissional e serviço de outra barbearia são TenantMismatch, cliente é
    # erro de validação (User não é TenantModel).
    with pytest.raises(TenantMismatch):
        reservar(ken["professional"], chun_li, corte, "12:00", "12:30")
    with pytest.raises(TenantMismatch):
        reservar(guile, chun_li, ken["service"], "12:00", "12:30")
    with pytest.raises(ValidationError) as erro:
        reservar(guile, ken["customer"], corte, "12:00", "12:30")
    assert set(erro.value.message_dict) == {"customer"}

    # Por fora do manager, as FK compostas (migration 0004) seguram no banco.
    for campo in ("professional", "customer", "service"):
        dados: dict[str, Any] = {
            "tenant": guile.tenant,
            "professional": guile,
            "customer": chun_li,
            "service": corte,
            "slot": slot("12:00", "12:30"),
            "source": BookingSource.LINK,
        }
        dados[campo] = ken[campo]
        with pytest.raises(IntegrityError), transaction.atomic():
            Booking.all_tenants.bulk_create([Booking(**dados)])

    # O mesmo horário em barbearias diferentes não briga, e cada uma só vê as suas.
    reservar(guile, chun_li, corte, "12:00", "12:30")
    with tenant_context(ken["tenant"]):
        assert Booking.objects.count() == 0
        reservar(ken["professional"], ken["customer"], ken["service"], "12:00", "12:30")
        assert Booking.objects.count() == 1
    assert Booking.objects.count() == 1
    assert Booking.all_tenants.count() == 2

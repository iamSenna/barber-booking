"""Issue #16, parte A: os services de reserva (criar, cancelar, remarcar) e suas regras,
sem passar pela API."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext

from accounts.models import Role, User
from catalog.models import Professional, Service
from scheduling.exceptions import (
    HorarioForaDaAgenda,
    HorarioIndisponivel,
    PrazoDeCancelamentoVencido,
    ReservaNaoAtiva,
    ReservaRecusada,
    ServicoNaoAtendido,
    TelefoneDeEquipe,
)
from scheduling.models import (
    Availability,
    Booking,
    BookingSource,
    BookingStatus,
    DateTimeTZRange,
)
from scheduling.selectors import Slot, horarios_livres
from scheduling.services import cancelar_reserva, criar_reserva, remarcar_reserva
from tenants import tenant_context
from tenants.context import TenantMismatch
from tenants.models import Tenant
from tests.support import SENHA

SEGUNDA = date(2026, 12, 7)
SP = ZoneInfo("America/Sao_Paulo")
# 8h em São Paulo da segunda: 1 h de antecedência para a janela das 9h (12:00Z).
AGORA = datetime(2026, 12, 7, 8, tzinfo=SP)
# 6h local: ainda dentro do prazo padrão de cancelamento (2 h antes) de qualquer horário do dia.
CEDO = datetime(2026, 12, 7, 6, tzinfo=SP)
CHUN_LI = "+5511999990003"
CAMMY = "+5511999990004"


def utc(hora: str, dia: date = SEGUNDA) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hora), tzinfo=UTC)


def faixa(inicio: str, fim: str) -> DateTimeTZRange:
    return DateTimeTZRange(utc(inicio), utc(fim), "[)")


@pytest.fixture
def ryu(db: None) -> Iterator[Tenant]:
    tenant = Tenant.objects.create(slug="ryu", name="Barbearia do Ryu")
    with tenant_context(tenant):
        yield tenant


@pytest.fixture
def guile(ryu: Tenant) -> Professional:
    profissional: Professional = Professional.objects.create(display_name="Guile")
    # 9h às 12h local (12:00Z–15:00Z).
    Availability.objects.create(
        professional=profissional, weekday=SEGUNDA.weekday(), start=time(9), end=time(12)
    )
    return profissional


@pytest.fixture
def corte(ryu: Tenant) -> Service:
    servico: Service = Service.objects.create(name="Corte", duration_minutes=30, price="35.00")
    return servico


def reservar(
    guile: Professional,
    corte: Service,
    inicio: str = "12:00",
    phone: str = CHUN_LI,
    source: str = BookingSource.LINK,
) -> Booking:
    feita = criar_reserva(
        professional=guile,
        service=corte,
        inicio=utc(inicio),
        phone=phone,
        name="Chun-Li",
        source=source,
        agora=AGORA,
    )
    assert not feita.repetida
    return feita.reserva


# --- criar -----------------------------------------------------------------------------------


def test_criar_reserva_cria_o_cliente_sem_senha_na_mesma_transacao(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    feita = criar_reserva(
        professional=guile,
        service=corte,
        inicio=utc("12:00"),
        phone=f" {CHUN_LI} ",
        name="Chun-Li",
        agora=AGORA,
    )

    reserva = feita.reserva
    assert not feita.repetida
    assert reserva.slot == faixa("12:00", "12:30")
    assert reserva.status == BookingStatus.CONFIRMED and reserva.source == BookingSource.LINK
    assert reserva.professional == guile and reserva.service == corte
    cliente = reserva.customer
    assert cliente.tenant == ryu and cliente.phone == CHUN_LI and cliente.name == "Chun-Li"
    assert cliente.role == Role.CLIENT and not cliente.has_usable_password()
    # O horário sumiu dos livres.
    assert Slot(utc("12:00"), utc("12:30")) not in horarios_livres(guile, corte, SEGUNDA, AGORA)


def test_cliente_que_ja_existe_e_reaproveitado(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    chun_li = User.objects.create_user(CHUN_LI, SENHA, tenant=ryu)
    cammy = User.objects.create_user(CAMMY, SENHA, tenant=ryu, name="Cammy White")

    reserva = reservar(guile, corte, "12:00")
    outra = reservar(guile, corte, "12:30", phone=CAMMY)

    assert reserva.customer == chun_li and outra.customer == cammy
    assert User.objects.filter(tenant=ryu).count() == 2
    chun_li.refresh_from_db()
    cammy.refresh_from_db()
    # Um pedido público não prova que controla o telefone: nome e senha de quem já tem conta
    # ficam como estavam (o nome do pedido só entra em conta nova).
    assert chun_li.name == "" and chun_li.check_password(SENHA)
    assert cammy.name == "Cammy White"


def test_telefone_da_equipe_nao_reserva_como_cliente(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    dono = User.objects.create_user("+5511999990001", SENHA, tenant=ryu, role=Role.OWNER)
    User.objects.create_user("+5511999990002", SENHA, tenant=ryu, role=Role.PROFESSIONAL)

    for phone in (dono.phone, "+5511999990002"):
        with pytest.raises(TelefoneDeEquipe) as erro:
            reservar(guile, corte, "12:00", phone=phone)
        assert erro.value.code == "telefone_de_equipe"

    assert not Booking.objects.exists()
    assert User.objects.filter(tenant=ryu).count() == 2
    dono.refresh_from_db()
    assert dono.role == Role.OWNER


def test_reserva_e_remarcacao_travam_a_agenda_do_profissional(
    guile: Professional, corte: Service
) -> None:
    tabela = Professional._meta.db_table

    def travou(queries: list[dict[str, str]]) -> bool:
        return any("FOR UPDATE" in q["sql"] and tabela in q["sql"] for q in queries)

    with CaptureQueriesContext(connection) as criando:
        reserva = reservar(guile, corte, "12:00")
    with CaptureQueriesContext(connection) as remarcando:
        remarcar_reserva(reserva, utc("13:00"), agora=CEDO)

    # O mesmo lock das escritas de agenda (`AgendaSerializer.lock_for_write`), tomado antes
    # de ler horários ou travar a reserva.
    assert travou(criando.captured_queries) and travou(remarcando.captured_queries)
    primeiro = next(q["sql"] for q in remarcando.captured_queries if "FOR UPDATE" in q["sql"])
    assert tabela in primeiro


def test_telefone_invalido_nao_grava_nada(guile: Professional, corte: Service) -> None:
    with pytest.raises(ValidationError):
        reservar(guile, corte, phone="11999990003")

    assert not Booking.objects.exists() and not User.objects.exists()


def test_mesmo_pedido_repetido_devolve_a_mesma_reserva(guile: Professional, corte: Service) -> None:
    reserva = reservar(guile, corte, "12:00")

    de_novo = criar_reserva(
        professional=guile, service=corte, inicio=utc("12:00"), phone=CHUN_LI, agora=AGORA
    )

    assert de_novo.repetida and de_novo.reserva == reserva
    assert Booking.objects.count() == 1
    # Cancelada, o pedido vale de novo e vira uma reserva nova.
    cancelar_reserva(reserva, agora=CEDO)
    terceira = reservar(guile, corte, "12:00")
    assert terceira != reserva and Booking.objects.count() == 2


def test_horario_de_outro_cliente_e_indisponivel(guile: Professional, corte: Service) -> None:
    reservar(guile, corte, "12:30")

    for inicio in ("12:30", "12:15", "12:45"):
        with pytest.raises(HorarioIndisponivel):
            reservar(guile, corte, inicio, phone=CAMMY)
    # Pedido recusado não deixa conta nova para trás.
    assert not User.objects.filter(phone=CAMMY).exists()
    # Encostar pode.
    assert reservar(guile, corte, "13:00", phone=CAMMY).slot == faixa("13:00", "13:30")
    assert User.objects.filter(phone=CAMMY).count() == 1
    assert Booking.objects.count() == 2


@pytest.mark.parametrize(
    ("inicio", "agora"),
    [
        ("11:45", AGORA),  # antes da janela
        ("14:45", AGORA),  # terminaria 15:15Z, depois do fim da janela
        ("12:20", AGORA),  # fora da grade de 15 min
        ("12:00", datetime(2026, 12, 7, 8, 30, tzinfo=SP)),  # sem a antecedência de 60 min
        ("12:00", AGORA - timedelta(days=31)),  # além do horizonte de 30 dias
        ("12:00", AGORA + timedelta(days=1)),  # já passou
    ],
)
def test_horario_fora_da_agenda(
    guile: Professional, corte: Service, inicio: str, agora: datetime
) -> None:
    with pytest.raises(HorarioForaDaAgenda) as erro:
        criar_reserva(
            professional=guile, service=corte, inicio=utc(inicio), phone=CHUN_LI, agora=agora
        )

    assert isinstance(erro.value, ReservaRecusada) and erro.value.code == "horario_fora_da_agenda"
    assert not Booking.objects.exists()


def test_dia_sem_atendimento_e_fora_da_agenda(guile: Professional, corte: Service) -> None:
    terca = SEGUNDA + timedelta(days=1)
    with pytest.raises(HorarioForaDaAgenda):
        criar_reserva(
            professional=guile,
            service=corte,
            inicio=utc("12:00", terca),
            phone=CHUN_LI,
            agora=AGORA,
        )


def test_inicio_sem_fuso_e_erro_de_programacao(guile: Professional, corte: Service) -> None:
    # Com uma reserva do mesmo cliente às 12:00Z já feita: o valor sem fuso, lido no fuso do
    # servidor, bateria com ela, e mesmo assim não pode voltar como "repetida".
    reserva = reservar(guile, corte, "12:00")
    sem_fuso = datetime(2026, 12, 7, 12)

    with pytest.raises(ValueError, match="fuso"):
        criar_reserva(
            professional=guile, service=corte, inicio=sem_fuso, phone=CHUN_LI, agora=AGORA
        )
    with pytest.raises(ValueError, match="fuso"):
        remarcar_reserva(reserva, sem_fuso, agora=CEDO)

    reserva.refresh_from_db()
    assert reserva.is_active and Booking.objects.count() == 1


def test_servico_nao_atendido(ryu: Tenant, guile: Professional, corte: Service) -> None:
    barba: Service = Service.objects.create(name="Barba", duration_minutes=30, price="20.00")
    ken_m: Professional = Professional.objects.create(display_name="Ken")
    barba.professionals.set([ken_m])
    with pytest.raises(ServicoNaoAtendido):
        reservar(guile, barba)

    corte.is_active = False
    corte.save()
    with pytest.raises(ServicoNaoAtendido):
        reservar(guile, corte)

    corte.is_active = True
    corte.save()
    guile.is_active = False
    guile.save()
    with pytest.raises(ServicoNaoAtendido):
        reservar(guile, corte)
    assert not Booking.objects.exists()


def test_catalogo_e_relido_dentro_do_lock(ryu: Tenant, guile: Professional, corte: Service) -> None:
    """A API resolve profissional e serviço antes da transação; uma edição do catálogo que
    entra no meio (desativar, mudar a duração) vale para a reserva, não o objeto velho."""
    Service.objects.filter(pk=corte.pk).update(is_active=False)
    assert corte.is_active  # o objeto em memória ficou para trás
    with pytest.raises(ServicoNaoAtendido):
        reservar(guile, corte)

    Service.objects.filter(pk=corte.pk).update(is_active=True, duration_minutes=60)
    reserva = reservar(guile, corte)
    assert reserva.slot == faixa("12:00", "13:00")

    Professional.objects.filter(pk=guile.pk).update(is_active=False)
    with pytest.raises(ServicoNaoAtendido):
        reservar(guile, corte, inicio="13:00")


def test_profissional_ou_servico_de_outra_barbearia_nao_entra(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    ken = Tenant.objects.create(slug="ken", name="Ken")
    with tenant_context(ken):
        bison: Professional = Professional.objects.create(display_name="Bison")

    with pytest.raises(TenantMismatch):
        reservar(bison, corte)
    with tenant_context(ken), pytest.raises(TenantMismatch):
        reservar(guile, corte)


def test_fonte_whatsapp_fica_registrada(guile: Professional, corte: Service) -> None:
    reserva = reservar(guile, corte, source=BookingSource.WHATSAPP)
    assert reserva.source == BookingSource.WHATSAPP


# --- cancelar --------------------------------------------------------------------------------


def test_cancelar_libera_o_horario_e_nao_cancela_duas_vezes(
    guile: Professional, corte: Service
) -> None:
    reserva = reservar(guile, corte, "12:00")

    cancelada = cancelar_reserva(reserva, agora=CEDO)

    assert cancelada.pk == reserva.pk and cancelada.status == BookingStatus.CANCELLED
    reserva.refresh_from_db()
    assert reserva.status == BookingStatus.CANCELLED
    assert Slot(utc("12:00"), utc("12:30")) in horarios_livres(guile, corte, SEGUNDA, AGORA)
    with pytest.raises(ReservaNaoAtiva):
        cancelar_reserva(reserva, agora=CEDO)
    with pytest.raises(ReservaNaoAtiva):
        cancelar_reserva(reserva, forcar=True, agora=AGORA)


def test_cliente_cancela_so_ate_o_prazo_da_barbearia(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    reserva = reservar(guile, corte, "12:00")  # 9h local; prazo padrão: 2 h antes

    # 7h01 local já passou do prazo; 7h em ponto ainda vale.
    with pytest.raises(PrazoDeCancelamentoVencido) as erro:
        cancelar_reserva(reserva, agora=utc("10:01"))
    assert erro.value.code == "prazo_vencido"
    reserva.refresh_from_db()
    assert reserva.is_active

    ryu.booking_cancel_min_hours = 0
    ryu.save()
    # Com zero, até o horário começar.
    with pytest.raises(PrazoDeCancelamentoVencido):
        cancelar_reserva(reserva, agora=utc("12:00:01"))
    assert cancelar_reserva(reserva, agora=utc("12:00")).status == BookingStatus.CANCELLED


def test_dono_e_profissional_cancelam_fora_do_prazo(guile: Professional, corte: Service) -> None:
    reserva = reservar(guile, corte, "12:00")

    # Já começou e mesmo assim: `forcar` é a camada de cima dizendo quem está pedindo.
    cancelada = cancelar_reserva(reserva, forcar=True, agora=utc("12:10"))

    assert cancelada.status == BookingStatus.CANCELLED


def test_reserva_atendida_nao_se_cancela(guile: Professional, corte: Service) -> None:
    reserva = reservar(guile, corte, "12:00")
    Booking.objects.filter(pk=reserva.pk).update(status=BookingStatus.DONE)

    with pytest.raises(ReservaNaoAtiva):
        cancelar_reserva(reserva, forcar=True, agora=AGORA)


def test_outra_barbearia_nao_enxerga_a_reserva(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    reserva = reservar(guile, corte, "12:00")
    ken = Tenant.objects.create(slug="ken", name="Ken")

    with tenant_context(ken), pytest.raises(Booking.DoesNotExist):
        cancelar_reserva(reserva, forcar=True, agora=AGORA)
    with tenant_context(ken), pytest.raises(Booking.DoesNotExist):
        remarcar_reserva(reserva, utc("13:00"), forcar=True, agora=AGORA)
    reserva.refresh_from_db()
    assert reserva.is_active


# --- remarcar --------------------------------------------------------------------------------


def test_remarcar_cancela_a_original_e_cria_outra(guile: Professional, corte: Service) -> None:
    reserva = reservar(guile, corte, "12:00", source=BookingSource.WHATSAPP)

    nova = remarcar_reserva(reserva, utc("13:00"), agora=CEDO)

    assert nova.pk != reserva.pk and nova.slot == faixa("13:00", "13:30")
    assert nova.customer == reserva.customer and nova.service == corte
    assert nova.professional == guile and nova.source == BookingSource.WHATSAPP
    assert nova.status == BookingStatus.CONFIRMED and nova.rescheduled_to is None
    reserva.refresh_from_db()
    assert reserva.status == BookingStatus.CANCELLED and reserva.rescheduled_to == nova
    livres = horarios_livres(guile, corte, SEGUNDA, AGORA)
    assert Slot(utc("12:00"), utc("12:30")) in livres
    assert Slot(utc("13:00"), utc("13:30")) not in livres


def test_remarcar_para_horario_ocupado_falha_e_mantem_a_original(
    guile: Professional, corte: Service
) -> None:
    reserva = reservar(guile, corte, "12:00")
    reservar(guile, corte, "13:00", phone=CAMMY)

    with pytest.raises(HorarioIndisponivel):
        remarcar_reserva(reserva, utc("13:00"), agora=CEDO)
    with pytest.raises(HorarioForaDaAgenda):
        remarcar_reserva(reserva, utc("16:00"), agora=CEDO)

    reserva.refresh_from_db()
    assert reserva.status == BookingStatus.CONFIRMED and reserva.slot == faixa("12:00", "12:30")
    assert reserva.rescheduled_to is None and Booking.objects.count() == 2


def test_remarcar_para_o_mesmo_horario_e_para_o_vizinho(
    guile: Professional, corte: Service
) -> None:
    reserva = reservar(guile, corte, "12:00")

    # Repetir o mesmo horário não gera outra reserva.
    mesma = remarcar_reserva(reserva, utc("12:00"), agora=CEDO)
    assert mesma.slot == faixa("12:00", "12:30") and mesma.pk == reserva.pk
    assert Booking.objects.count() == 1
    # Cruzando o próprio horário também.
    vizinha = remarcar_reserva(mesma, utc("12:15"), agora=CEDO)
    assert vizinha.slot == faixa("12:15", "12:45")
    assert Booking.objects.filter(status=BookingStatus.CONFIRMED).count() == 1


def test_remarcar_respeita_o_prazo_e_a_situacao(guile: Professional, corte: Service) -> None:
    reserva = reservar(guile, corte, "12:00")

    with pytest.raises(PrazoDeCancelamentoVencido):
        remarcar_reserva(reserva, utc("13:00"), agora=utc("10:30"))
    reserva.refresh_from_db()
    assert reserva.is_active

    nova = remarcar_reserva(reserva, utc("13:00"), forcar=True, agora=utc("10:30"))
    assert nova.is_active
    with pytest.raises(ReservaNaoAtiva):
        remarcar_reserva(reserva, utc("14:00"), forcar=True, agora=AGORA)


def test_remarcar_mantem_aguardando_sinal(guile: Professional, corte: Service) -> None:
    reserva = reservar(guile, corte, "12:00")
    Booking.objects.filter(pk=reserva.pk).update(status=BookingStatus.PENDING_PAYMENT)

    nova = remarcar_reserva(reserva, utc("13:00"), agora=CEDO)

    assert nova.status == BookingStatus.PENDING_PAYMENT


# --- Tenant ----------------------------------------------------------------------------------


@pytest.mark.django_db
def test_prazo_de_cancelamento_do_tenant_tem_limite() -> None:
    assert Tenant.objects.create(slug="a0", name="A").booking_cancel_min_hours == 2
    with pytest.raises(ValidationError) as erro:
        Tenant.objects.create(slug="a1", name="A", booking_cancel_min_hours=7 * 24 + 1)
    assert "booking_cancel_min_hours" in erro.value.message_dict
    with pytest.raises(IntegrityError), transaction.atomic():
        Tenant.objects.bulk_create([Tenant(slug="a2", name="A", booking_cancel_min_hours=200)])

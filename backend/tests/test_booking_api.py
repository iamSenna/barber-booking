"""Issue #16, parte B: a API da reserva. Criar é público e devolve o token do link "meu
horário" (ADR 0005); cancelar e remarcar são do dono e do profissional pela sessão, e do
cliente pelo token da própria reserva. Limites por IP e por telefone na criação."""

import inspect
import logging
import re
import time as time_module
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from threading import Barrier, Event
from typing import Any
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from django.core import signing
from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from django.test import Client
from redis.exceptions import ConnectionError as RedisConnectionError

from accounts.models import Role, User
from catalog.models import Professional, Service
from scheduling import views
from scheduling.models import Availability, Booking, BookingOperation, BookingStatus
from scheduling.serializers import BookingCreateSerializer
from scheduling.tokens import SALT, reserva_do_token
from tenants import tenant_context
from tenants.models import Tenant
from tests.support import KEN, RYU, SENHA, Api

BOOKINGS = "/api/v1/bookings"
SP = ZoneInfo("America/Sao_Paulo")
TELEFONE = "+5511999990003"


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
    return User.objects.create_user(TELEFONE, None, tenant=ryu, name="Chun-Li")


@pytest.fixture
def guile(ryu: Tenant, barbeiro_ryu: User) -> Professional:
    with tenant_context(ryu):
        profissional: Professional = Professional.objects.create(
            display_name="Guile", user=barbeiro_ryu
        )
        # Segunda, 9h às 12h local.
        Availability.objects.create(
            professional=profissional, weekday=0, start=time(9), end=time(12)
        )
        return profissional


@pytest.fixture
def zangief(ryu: Tenant) -> Professional:
    with tenant_context(ryu):
        profissional: Professional = Professional.objects.create(display_name="Zangief")
        Availability.objects.create(
            professional=profissional, weekday=0, start=time(9), end=time(12)
        )
        return profissional


@pytest.fixture
def corte(ryu: Tenant) -> Service:
    with tenant_context(ryu):
        servico: Service = Service.objects.create(name="Corte", duration_minutes=30, price="35.00")
        return servico


def proxima_segunda() -> datetime:
    """9h local da próxima segunda: pelo menos 1 dia à frente e dentro dos 30 dias."""
    hoje = datetime.now(tz=SP).date()
    dias = (7 - hoje.weekday()) % 7 or 7
    return datetime.combine(hoje + timedelta(days=dias), time(9), tzinfo=SP)


def horario(minutos: int = 0) -> str:
    return (proxima_segunda() + timedelta(minutes=minutos)).isoformat()


def pedido(professional: Professional, service: Service, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "professional": professional.pk,
        "service": service.pk,
        "start": horario(),
        "phone": TELEFONE,
        "name": "Chun-Li",
    }
    return {**base, **extra}


def reservar(api: Api, professional: Professional, service: Service, **extra: Any) -> Any:
    resposta = api.post(BOOKINGS, pedido(professional, service, **extra))
    assert resposta.status_code == 201, resposta.content
    return resposta.json()


def por_token(token: str, acao: str = "") -> str:
    return f"{BOOKINGS}/r/{token}{acao}"


def lista(**filtros: str) -> str:
    """URL da lista da equipe: `from`/`to` são obrigatórios; sem eles, a semana da reserva."""
    query = {"from": horario(-60), "to": horario(7 * 24 * 60), **filtros}
    return f"{BOOKINGS}?" + "&".join(f"{k}={quote(v)}" for k, v in query.items())


# --- criar (público) -------------------------------------------------------------------------


def test_cliente_reserva_sem_conta_e_recebe_o_token(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    resposta = Api(RYU).post(BOOKINGS, pedido(guile, corte))

    assert resposta.status_code == 201, resposta.content
    corpo = resposta.json()
    assert corpo["professional"] == guile.pk and corpo["service"] == corte.pk
    assert "customer" not in corpo
    assert corpo["start"] == horario() and corpo["end"] == horario(30)
    assert corpo["timezone"] == "America/Sao_Paulo"
    assert corpo["status"] == "confirmed" and corpo["source"] == "link"
    assert isinstance(corpo["token"], str) and corpo["token"]
    # A conta nasceu sem senha e a resposta não abriu sessão.
    cliente = User.objects.get(tenant=ryu, phone=TELEFONE)
    assert cliente.role == Role.CLIENT and not cliente.has_usable_password()
    assert "sessionid" not in resposta.cookies
    with tenant_context(ryu):
        assert Booking.objects.get(pk=corpo["id"]).customer == cliente


def test_pedido_repetido_devolve_a_mesma_reserva_sem_token(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    api = Api(RYU)
    primeira = reservar(api, guile, corte)

    repetida = api.post(BOOKINGS, pedido(guile, corte, name="Outro nome"))

    assert repetida.status_code == 200, repetida.content
    # Só o que o pedido já trazia (id e horário) e o token nulo: repetir o pedido não prova
    # ser o cliente, então nem o nome gravado nem outro link saem (decisão de 05/12).
    assert repetida.json() == {
        "id": primeira["id"],
        "start": primeira["start"],
        "end": primeira["end"],
        "timezone": "America/Sao_Paulo",
        "token": None,
    }
    with tenant_context(ryu):
        assert Booking.objects.count() == 1


def test_recusas_da_agenda_sao_409_com_codigo(
    ryu: Tenant, guile: Professional, zangief: Professional, corte: Service, barbeiro_ryu: User
) -> None:
    api = Api(RYU)
    reservar(api, guile, corte)

    casos = {
        "horario_indisponivel": pedido(guile, corte, phone="+5511999990004"),
        "horario_fora_da_agenda": pedido(guile, corte, start=horario(-60)),
        "telefone_de_equipe": pedido(guile, corte, phone=barbeiro_ryu.phone, start=horario(60)),
    }
    for codigo, dados in casos.items():
        resposta = api.post(BOOKINGS, dados)
        assert resposta.status_code == 409, (codigo, resposta.content)
        assert resposta.json()["code"] == codigo
        assert resposta.json()["detail"]

    with tenant_context(ryu):
        corte.professionals.add(zangief)
    nao_atendido = api.post(BOOKINGS, pedido(guile, corte, start=horario(60)))
    assert nao_atendido.status_code == 409
    assert nao_atendido.json()["code"] == "servico_nao_atendido"


def test_pedido_mal_formado_e_400(
    ryu: Tenant, ken: Tenant, guile: Professional, corte: Service
) -> None:
    api = Api(RYU)
    with tenant_context(ken):
        dhalsim = Professional.objects.create(display_name="Dhalsim")

    telefone = api.post(BOOKINGS, pedido(guile, corte, phone="11999990003"))
    assert telefone.status_code == 400 and "phone" in telefone.json()

    de_outra = api.post(BOOKINGS, pedido(dhalsim, corte))
    assert de_outra.status_code == 400 and "professional" in de_outra.json()

    sem_fuso = api.post(BOOKINGS, pedido(guile, corte, start=horario()[:-6]))
    assert sem_fuso.status_code == 400 and "start" in sem_fuso.json()

    with tenant_context(ryu):
        assert Booking.objects.count() == 0


def test_criar_exige_csrf_mesmo_sem_sessao(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    """Um formulário em outro site não reserva aqui com o navegador do visitante: sem o cookie
    `csrftoken` e o header `X-CSRFToken` o POST público é 403, como no login."""
    client = Client(enforce_csrf_checks=True)
    dados = pedido(guile, corte)

    sem_csrf = client.post(BOOKINGS, dados, HTTP_HOST=RYU)  # formulário, sem token
    assert sem_csrf.status_code == 403, sem_csrf.content
    sem_csrf_json = client.post(BOOKINGS, dados, content_type="application/json", HTTP_HOST=RYU)
    assert sem_csrf_json.status_code == 403
    with tenant_context(ryu):
        assert Booking.objects.count() == 0

    client.get("/api/v1/auth/csrf", HTTP_HOST=RYU)
    com_csrf = client.post(
        BOOKINGS,
        dados,
        content_type="application/json",
        HTTP_HOST=RYU,
        HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
    )
    assert com_csrf.status_code == 201, com_csrf.content


def test_host_da_plataforma_nao_tem_reserva(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    resposta = Api("localhost").post(BOOKINGS, pedido(guile, corte))
    assert resposta.status_code == 404
    assert resposta.json()["code"] == "platform_host"


def test_dono_reserva_pelo_painel(dono_ryu: User, guile: Professional, corte: Service) -> None:
    corpo = reservar(Api(RYU, dono_ryu), guile, corte)
    assert corpo["source"] == "painel"
    assert corpo["token"]


@pytest.mark.parametrize("verificar", [False, True])
def test_criacao_pelo_profissional_so_na_propria_agenda(
    ryu: Tenant,
    barbeiro_ryu: User,
    dono_ryu: User,
    guile: Professional,
    zangief: Professional,
    corte: Service,
    settings: Any,
    verificar: bool,
) -> None:
    settings.CUSTOMER_VERIFICATION_REQUIRED = verificar
    api = Api(RYU, barbeiro_ryu)
    api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    with tenant_context(ryu):
        zangief.user = dono_ryu
        zangief.save()
    negada = api.post(BOOKINGS, pedido(zangief, corte))
    assert negada.status_code == 403
    assert set(negada.json()) == {"detail"}
    with tenant_context(ryu):
        assert not Booking.objects.exists() and not BookingOperation.objects.exists()
        assert not User.objects.filter(tenant=ryu, phone=TELEFONE).exists()

    propria = reservar(api, guile, corte)
    assert propria["source"] == "painel" and propria["token"]
    assert api.post(BOOKINGS, pedido(guile, corte)).status_code == 200
    assert api.post(BOOKINGS, pedido(zangief, corte)).status_code == 403
    # O dono também atende, mas pode reservar para o colega.
    outra = reservar(Api(RYU, dono_ryu), guile, corte, start=horario(30))
    assert outra["source"] == "painel" and outra["token"]


def test_profissional_sem_vinculo_nao_reserva_nem_reutiliza_chave(
    ryu: Tenant,
    barbeiro_ryu: User,
    guile: Professional,
    zangief: Professional,
    corte: Service,
) -> None:
    api = Api(RYU, barbeiro_ryu)
    assert api.post(BOOKINGS, pedido(zangief, corte)).status_code == 403
    api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    reservar(api, guile, corte)
    with tenant_context(ryu):
        guile.user = None
        guile.save()
    assert api.post(BOOKINGS, pedido(guile, corte)).status_code == 403
    with tenant_context(ryu):
        assert Booking.objects.count() == BookingOperation.objects.count() == 1


def test_profissional_inativo_nao_reserva_na_agenda_desativada(
    ryu: Tenant, barbeiro_ryu: User, guile: Professional, corte: Service
) -> None:
    with tenant_context(ryu):
        guile.is_active = False
        guile.save()
    assert Api(RYU, barbeiro_ryu).post(BOOKINGS, pedido(guile, corte)).status_code == 403


@pytest.mark.parametrize("com_chave", [False, True])
def test_criacao_reconfere_vinculo_apos_validar_pedido(
    ryu: Tenant,
    barbeiro_ryu: User,
    guile: Professional,
    corte: Service,
    monkeypatch: pytest.MonkeyPatch,
    com_chave: bool,
) -> None:
    api = Api(RYU, barbeiro_ryu)
    if com_chave:
        api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    validar = BookingCreateSerializer.is_valid

    def desvincular(*args: Any, **kwargs: Any) -> bool:
        valido = validar(*args, **kwargs)
        Professional.objects.filter(pk=guile.pk).update(user=None)
        return valido

    monkeypatch.setattr(BookingCreateSerializer, "is_valid", desvincular)
    assert api.post(BOOKINGS, pedido(guile, corte)).status_code == 403
    with tenant_context(ryu):
        assert not Booking.objects.exists() and not BookingOperation.objects.exists()


# --- pelo token (cliente) --------------------------------------------------------------------


def test_token_le_cancela_e_remarca_so_a_propria_reserva(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    api = Api(RYU)
    minha = reservar(api, guile, corte)
    de_outro = reservar(api, guile, corte, phone="+5511999990005", start=horario(60), name="Dan")

    leitura = api.get(por_token(minha["token"]))
    assert leitura.status_code == 200, leitura.content
    assert leitura.json()["id"] == minha["id"] and "token" not in leitura.json()

    # O token da minha reserva não alcança a do Dan: nem por id, nem por horário.
    remarcada = api.post(por_token(minha["token"], "/reschedule"), {"start": horario(30)})
    assert remarcada.status_code == 201, remarcada.content
    nova = remarcada.json()
    assert nova["id"] not in (minha["id"], de_outro["id"])
    assert nova["start"] == horario(30) and nova["token"] and nova["token"] != minha["token"]

    with tenant_context(ryu):
        assert Booking.objects.get(pk=minha["id"]).status == BookingStatus.CANCELLED
        assert Booking.objects.get(pk=de_outro["id"]).status == BookingStatus.CONFIRMED

    # O link antigo (o do WhatsApp do cliente) continua valendo: abre a reserva nova
    # (decisão de 07/12), e a leitura da antiga diz para onde ela foi.
    pelo_velho = api.get(por_token(minha["token"]))
    assert pelo_velho.status_code == 200, pelo_velho.content
    assert pelo_velho.json()["id"] == nova["id"] and pelo_velho.json()["rescheduled_to"] is None
    assert api.get(por_token(nova["token"])).json() == pelo_velho.json()
    with tenant_context(ryu):
        assert Booking.objects.get(pk=minha["id"]).rescheduled_to_id == nova["id"]

    # ...e cancela a nova, só ela.
    cancelada = api.post(por_token(minha["token"], "/cancel"), None)
    assert cancelada.status_code == 200, cancelada.content
    assert cancelada.json()["id"] == nova["id"] and cancelada.json()["status"] == "cancelled"
    de_novo = api.post(por_token(nova["token"], "/cancel"), None)
    assert de_novo.status_code == 409 and de_novo.json()["code"] == "reserva_nao_ativa"
    with tenant_context(ryu):
        assert Booking.objects.get(pk=de_outro["id"]).status == BookingStatus.CONFIRMED


def test_link_antigo_segue_a_cadeia_de_remarcacoes(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    api = Api(RYU)
    primeira = reservar(api, guile, corte)
    segunda = api.post(por_token(primeira["token"], "/reschedule"), {"start": horario(30)}).json()
    # Remarcando de novo pelo link ANTIGO: ele age sobre a segunda e cria a terceira.
    terceira_resp = api.post(por_token(primeira["token"], "/reschedule"), {"start": horario(60)})
    assert terceira_resp.status_code == 201, terceira_resp.content
    terceira = terceira_resp.json()

    for token in (primeira["token"], segunda["token"], terceira["token"]):
        assert api.get(por_token(token)).json()["id"] == terceira["id"]
    with tenant_context(ryu):
        assert Booking.objects.get(pk=primeira["id"]).rescheduled_to_id == segunda["id"]
        assert Booking.objects.get(pk=segunda["id"]).rescheduled_to_id == terceira["id"]
        assert Booking.objects.filter(status=BookingStatus.CONFIRMED).count() == 1


def test_link_antigo_vale_pelo_horario_da_reserva_vigente(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    """O prazo do link é o fim do horário em que a cadeia termina, não o da reserva original."""
    api = Api(RYU)
    original = reservar(api, guile, corte)
    nova = api.post(por_token(original["token"], "/reschedule"), {"start": horario(60)}).json()

    # O horário original já passou, mas a cadeia leva a uma reserva futura: o link antigo vale.
    with tenant_context(ryu):
        ontem = datetime.now(tz=SP) - timedelta(days=1)
        Booking.objects.filter(pk=original["id"]).update(
            slot=(ontem, ontem + timedelta(minutes=30))
        )
    pelo_antigo = api.get(por_token(original["token"]))
    assert pelo_antigo.status_code == 200, pelo_antigo.content
    assert pelo_antigo.json()["id"] == nova["id"]

    # O inverso também: se a reserva vigente já terminou, nenhum link da cadeia abre mais.
    with tenant_context(ryu):
        Booking.objects.filter(pk=nova["id"]).update(slot=(ontem, ontem + timedelta(minutes=30)))
    for token in (original["token"], nova["token"]):
        vencido = api.get(por_token(token))
        assert vencido.status_code == 404 and vencido.json()["code"] == "token_invalido"


def test_banco_so_deixa_reserva_cancelada_apontar_para_outra(
    ryu: Tenant, ken: Tenant, guile: Professional, corte: Service
) -> None:
    api = Api(RYU)
    a = reservar(api, guile, corte)["id"]
    b = reservar(api, guile, corte, start=horario(30), phone="+5511999990005", name="Dan")["id"]
    with tenant_context(ken):
        de_ken = Booking.objects.create(
            professional=Professional.objects.create(display_name="Ken"),
            customer=User.objects.create_user("+5511999990006", None, tenant=ken, name="Eliza"),
            service=Service.objects.create(name="Corte", duration_minutes=30, price="35.00"),
            slot=(proxima_segunda(), proxima_segunda() + timedelta(minutes=30)),
            source="link",
        )

    # Reserva do mesmo cliente de `a`, num horário livre: o único alvo válido para a cadeia.
    mesma_cliente = reservar(api, guile, corte, start=horario(60))["id"]

    with tenant_context(ryu):
        confirmada = Booking.objects.filter(pk=a)
        cancelada = Booking.objects.filter(pk=a, status=BookingStatus.CONFIRMED)
        # Confirmada não aponta para ninguém; cancelada não aponta para si mesma, nem para
        # reserva de outro cliente (o link antigo seguiria até ela), nem para reserva de outra
        # barbearia (FKs compostas da migration 0005).
        for alvo in (mesma_cliente, a):
            with pytest.raises(IntegrityError), transaction.atomic():
                confirmada.update(rescheduled_to=alvo)
        for alvo in (a, b):
            with pytest.raises(IntegrityError), transaction.atomic():
                cancelada.update(status=BookingStatus.CANCELLED, rescheduled_to=alvo)
        # O ORM já recusa cruzar tenant (`TenantMismatch`); em SQL direto, quem recusa é a FK.
        # O `UPDATE` fica no tenant corrente (`tenant_id` no WHERE), como todo SQL à mão aqui.
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                "UPDATE scheduling_booking SET status = 'cancelled', rescheduled_to_id = %s "
                "WHERE id = %s AND tenant_id = %s",
                [de_ken.pk, a, ryu.pk],
            )
        assert cancelada.update(status=BookingStatus.CANCELLED, rescheduled_to=mesma_cliente) == 1


def test_token_nao_vale_em_outra_barbearia_nem_adulterado_nem_vencido(
    ryu: Tenant, ken: Tenant, guile: Professional, corte: Service
) -> None:
    token = reservar(Api(RYU), guile, corte)["token"]

    em_ken = Api(KEN).get(por_token(token))
    assert em_ken.status_code == 404 and em_ken.json()["code"] == "token_invalido"

    api = Api(RYU)
    adulterado = token[:-3] + ("AAA" if not token.endswith("AAA") else "BBB")
    assert api.get(por_token(adulterado)).status_code == 404
    assert api.post(por_token(adulterado, "/cancel"), None).status_code == 404

    with tenant_context(ryu):
        reserva = Booking.objects.get()
    assinador = signing.Signer(salt=SALT)
    sem_reserva = assinador.sign_object(
        {"booking_id": reserva.pk + 1000, "tenant_id": ryu.pk}, compress=False
    )
    assert api.get(por_token(sem_reserva)).status_code == 404
    torto = assinador.sign_object({"booking_id": str(reserva.pk), "tenant_id": ryu.pk})
    assert api.get(por_token(torto)).status_code == 404
    # Com carimbo de hora (`signing.dumps`, mesma chave e salt) a assinatura confere, mas o
    # conteúdo não é o esperado: 404, não 500.
    com_hora = signing.dumps({"booking_id": reserva.pk, "tenant_id": ryu.pk}, salt=SALT)
    assert api.get(por_token(com_hora)).status_code == 404

    # Vencido é a reserva já ter terminado: a validade não vem no token, vem do horário.
    assert api.get(por_token(token)).status_code == 200
    with tenant_context(ryu):
        ontem = datetime.now(tz=SP) - timedelta(days=1)
        Booking.objects.filter(pk=reserva.pk).update(slot=(ontem, ontem + timedelta(minutes=30)))
    vencido = api.get(por_token(token))
    assert vencido.status_code == 404 and vencido.json()["code"] == "token_invalido"

    with tenant_context(ryu):
        assert Booking.objects.get().status == BookingStatus.CONFIRMED


def test_cliente_respeita_o_prazo_da_barbearia(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    ryu.booking_cancel_min_hours = 168
    ryu.save()
    api = Api(RYU)
    token = reservar(api, guile, corte)["token"]

    cancelar = api.post(por_token(token, "/cancel"), None)
    assert cancelar.status_code == 409 and cancelar.json()["code"] == "prazo_vencido"
    remarcar = api.post(por_token(token, "/reschedule"), {"start": horario(30)})
    assert remarcar.status_code == 409 and remarcar.json()["code"] == "prazo_vencido"
    with tenant_context(ryu):
        assert Booking.objects.get().status == BookingStatus.CONFIRMED


def test_remarcar_para_horario_ocupado_falha_e_mantem_a_original(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    api = Api(RYU)
    minha = reservar(api, guile, corte)
    reservar(api, guile, corte, phone="+5511999990005", start=horario(60))

    resposta = api.post(por_token(minha["token"], "/reschedule"), {"start": horario(60)})

    assert resposta.status_code == 409
    assert resposta.json()["code"] == "horario_indisponivel"
    with tenant_context(ryu):
        assert Booking.objects.get(pk=minha["id"]).status == BookingStatus.CONFIRMED
        assert Booking.objects.count() == 2


# --- pela sessão (dono e profissional) ------------------------------------------------------


def test_profissional_so_mexe_na_propria_agenda_e_dono_em_todas(
    ryu: Tenant,
    dono_ryu: User,
    barbeiro_ryu: User,
    guile: Professional,
    zangief: Professional,
    corte: Service,
) -> None:
    ryu.booking_cancel_min_hours = 168  # o prazo do cliente não vale para a equipe
    ryu.save()
    publico = Api(RYU)
    do_guile = reservar(publico, guile, corte)
    do_zangief = reservar(publico, zangief, corte)

    barbeiro = Api(RYU, barbeiro_ryu)
    alheia = barbeiro.post(f"{BOOKINGS}/{do_zangief['id']}/cancel", None)
    assert alheia.status_code == 404

    remarcada = barbeiro.post(f"{BOOKINGS}/{do_guile['id']}/reschedule", {"start": horario(30)})
    assert remarcada.status_code == 201, remarcada.content
    assert remarcada.json()["start"] == horario(30) and remarcada.json()["token"]

    dono = Api(RYU, dono_ryu)
    cancelada = dono.post(f"{BOOKINGS}/{do_zangief['id']}/cancel", None)
    assert cancelada.status_code == 200, cancelada.content
    assert cancelada.json()["status"] == "cancelled"


def test_cliente_logado_anonimo_e_outra_barbearia_nao_mexem_pela_sessao(
    ryu: Tenant, ken: Tenant, cliente_ryu: User, guile: Professional, corte: Service
) -> None:
    reserva = reservar(Api(RYU), guile, corte)
    url = f"{BOOKINGS}/{reserva['id']}/cancel"

    assert Api(RYU).post(url, None).status_code == 403
    assert Api(RYU, cliente_ryu).post(url, None).status_code == 403
    dono_ken = User.objects.create_user("+5511999990007", SENHA, tenant=ken, role=Role.OWNER)
    assert Api(KEN, dono_ken).post(url, None).status_code == 404
    with tenant_context(ryu):
        assert Booking.objects.get().status == BookingStatus.CONFIRMED


# --- limites ---------------------------------------------------------------------------------


def test_limite_por_ip_na_criacao(ryu: Tenant, guile: Professional, corte: Service) -> None:
    api = Api(RYU)
    # Sem telefone o limite por telefone não conta; sobra o por IP.
    invalido = {k: v for k, v in pedido(guile, corte).items() if k != "phone"}
    for _ in range(20):
        assert api.post(BOOKINGS, invalido).status_code == 400
    bloqueado = api.post(BOOKINGS, invalido)
    assert bloqueado.status_code == 429
    assert "Retry-After" in bloqueado.headers
    # Ler pelo token não tem limite.
    assert api.get(por_token("x")).status_code == 404


def test_limite_por_telefone_na_criacao(ryu: Tenant, guile: Professional, corte: Service) -> None:
    api = Api(RYU)
    for _ in range(5):
        assert api.post(BOOKINGS, pedido(guile, corte, start=horario(-120))).status_code == 409
    bloqueado = api.post(BOOKINGS, pedido(guile, corte, start=horario(-120)))
    assert bloqueado.status_code == 429
    # Outro telefone, mesmo IP, segue (o limite por IP é maior).
    outro = api.post(BOOKINGS, pedido(guile, corte, phone="+5511999990006"))
    assert outro.status_code == 201


def test_limite_por_telefone_vale_para_formulario(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    """Corpo `application/x-www-form-urlencoded` (um `QueryDict`) conta no limite por telefone
    como o JSON: não dá para escapar do 5/min mudando o formato do pedido."""
    api = Api(RYU)
    dados = pedido(guile, corte, start=horario(-120))
    for _ in range(5):
        resposta = api.client.post(BOOKINGS, dados, HTTP_HOST=RYU)
        assert resposta.status_code == 409, resposta.content
    assert api.client.post(BOOKINGS, dados, HTTP_HOST=RYU).status_code == 429


def test_equipe_logada_nao_tem_limite(dono_ryu: User, guile: Professional, corte: Service) -> None:
    dono = Api(RYU, dono_ryu)
    for i in range(6):
        reservar(dono, guile, corte, start=horario(30 * i))


def test_limite_conta_com_incr_atomico(ryu: Tenant, guile: Professional, corte: Service) -> None:
    """A chave da janela guarda um inteiro incrementado (`INCR`), não a lista de carimbos do
    `SimpleRateThrottle`: pedidos simultâneos não leem a mesma contagem velha."""
    api = Api(RYU)
    antes = int(time_module.time() // 60)
    for _ in range(3):
        api.post(BOOKINGS, pedido(guile, corte, start=horario(-120)))
    # A janela (minuto) pode virar durante o teste: aceita a de antes ou a de depois.
    janelas = {antes, int(time_module.time() // 60)}
    contagens = {j: cache.get(f"throttle_bookings.phone_{ryu.pk}:{TELEFONE}:{j}") for j in janelas}
    assert sum(c or 0 for c in contagens.values()) == 3 and all(
        isinstance(c, int) for c in contagens.values() if c is not None
    )
    chave = next(
        f"throttle_bookings.phone_{ryu.pk}:{TELEFONE}:{j}" for j, c in contagens.items() if c
    )
    redis = cache._cache.get_client(chave)  # type: ignore[attr-defined]
    assert 0 < redis.ttl(cache.make_key(chave)) <= 61


class _RedisFora:
    def add(self, *args: Any, **kwargs: Any) -> bool:
        raise RedisConnectionError("fora do ar")

    incr = add


def test_sem_redis_o_limite_deixa_passar_e_avisa(
    ryu: Tenant,
    guile: Professional,
    corte: Service,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Redis fora: a reserva continua (o banco já impede duplicidade) e fica um aviso no log
    (decisão de 05/12), em vez de 500 ou 503 para todo mundo."""
    monkeypatch.setattr(views._ThrottleDeReserva, "cache", _RedisFora())
    with caplog.at_level(logging.WARNING, logger="core.throttling"):
        resposta = Api(RYU).post(BOOKINGS, pedido(guile, corte))
    assert resposta.status_code == 201, resposta.content
    assert "sem Redis" in caplog.text


# --- "pronto quando" -------------------------------------------------------------------------


def test_nenhuma_view_grava_booking() -> None:
    """Issue #16: a API só lê `Booking`; quem grava é `scheduling.services`."""
    modulo = inspect.getsource(views)
    assert not re.search(r"Booking\.(objects|all_tenants)\.(create|update|bulk_create)\(", modulo)
    viewset = inspect.getsource(views.BookingViewSet)
    assert not re.search(r"\.(save|create|update|delete|bulk_create)\(", viewset)


# --- ler pela sessão de equipe (#35) ---------------------------------------------------------


def test_lista_e_detalhe_respeitam_a_agenda_de_cada_um(
    ryu: Tenant,
    dono_ryu: User,
    barbeiro_ryu: User,
    guile: Professional,
    zangief: Professional,
    corte: Service,
) -> None:
    publico = Api(RYU)
    do_guile = reservar(publico, guile, corte)
    do_zangief = reservar(publico, zangief, corte, phone="+5511999990004")

    barbeiro = Api(RYU, barbeiro_ryu)
    minhas = barbeiro.get(lista())
    assert minhas.status_code == 200, minhas.content
    assert [r["id"] for r in minhas.json()["results"]] == [do_guile["id"]]
    assert minhas.json()["results"][0]["customer"] == {"phone": TELEFONE, "name": "Chun-Li"}
    assert all("token" not in r for r in minhas.json()["results"])
    assert barbeiro.get(f"{BOOKINGS}/{do_zangief['id']}").status_code == 404
    assert barbeiro.get(lista(professional=str(zangief.pk))).json()["count"] == 0

    dono = Api(RYU, dono_ryu)
    ids = {r["id"] for r in dono.get(lista()).json()["results"]}
    assert ids == {do_guile["id"], do_zangief["id"]}
    assert dono.get(lista(professional=str(zangief.pk))).json()["count"] == 1


def test_lista_filtra_ordena_e_exige_fuso(
    ryu: Tenant, dono_ryu: User, guile: Professional, corte: Service
) -> None:
    publico = Api(RYU)
    tarde = reservar(publico, guile, corte, start=horario(60))
    cedo = reservar(publico, guile, corte, phone="+5511999990004")
    dono = Api(RYU, dono_ryu)

    corpo = dono.get(lista()).json()
    assert [r["id"] for r in corpo["results"]] == [cedo["id"], tarde["id"]]

    depois = dono.get(lista(**{"from": horario(30)})).json()
    assert [r["id"] for r in depois["results"]] == [tarde["id"]]
    antes = dono.get(lista(to=horario(60))).json()  # `to` exclusive: a das 10h fica fora
    assert [r["id"] for r in antes["results"]] == [cedo["id"]]
    na_borda = dono.get(lista(**{"from": horario(60)})).json()  # `from` inclusive
    assert [r["id"] for r in na_borda["results"]] == [tarde["id"]]

    dono.post(f"{BOOKINGS}/{cedo['id']}/cancel", None)
    canceladas = dono.get(lista(status="cancelled")).json()
    assert [r["id"] for r in canceladas["results"]] == [cedo["id"]]
    assert dono.get(lista(status="xis")).status_code == 400
    assert dono.get(lista(professional="abc")).status_code == 400
    assert dono.get(lista(professional="²")).status_code == 400  # "²" passa no isdigit
    assert dono.get(lista(professional="0")).json()["results"] == []
    assert dono.get(lista(professional="")).json()["count"] == 2

    # `from` e `to` são obrigatórios (issue #35) e com fuso, como o `start` do POST.
    assert dono.get(BOOKINGS).status_code == 400
    assert dono.get(f"{BOOKINGS}?from={quote(horario())}").json() == {
        "to": "Obrigatório: instante ISO 8601 com fuso."
    }
    assert dono.get(f"{BOOKINGS}?to={quote(horario())}").json() == {
        "from": "Obrigatório: instante ISO 8601 com fuso."
    }
    sem_fuso = proxima_segunda().replace(tzinfo=None).isoformat()
    assert dono.get(lista(**{"from": sem_fuso})).status_code == 400
    assert dono.get(lista(to=proxima_segunda().date().isoformat())).status_code == 400


def test_detalhe_devolve_o_token_que_o_post_devolveu(
    ryu: Tenant, dono_ryu: User, barbeiro_ryu: User, guile: Professional, corte: Service
) -> None:
    criada = reservar(Api(RYU), guile, corte)
    dono = Api(RYU, dono_ryu)

    detalhe = dono.get(f"{BOOKINGS}/{criada['id']}")
    assert detalhe.status_code == 200, detalhe.content
    corpo = detalhe.json()
    assert corpo == {**criada, "customer": {"phone": TELEFONE, "name": "Chun-Li"}}
    # Sem carimbo de hora na assinatura, é a mesma string que o cliente recebeu (issue #35).
    assert corpo["token"] == criada["token"]
    with tenant_context(ryu):
        assert reserva_do_token(corpo["token"]).pk == criada["id"]

    # Remarcada: o detalhe da antiga ainda devolve o token original, que abre a reserva atual
    # da cadeia, como o do POST.
    nova = dono.post(f"{BOOKINGS}/{criada['id']}/reschedule", {"start": horario(60)}).json()
    antigo = dono.get(f"{BOOKINGS}/{criada['id']}").json()
    assert antigo["rescheduled_to"] == nova["id"]
    assert antigo["token"] == criada["token"]
    with tenant_context(ryu):
        assert reserva_do_token(antigo["token"]).pk == nova["id"]
        assert reserva_do_token(criada["token"]).pk == nova["id"]
    assert Api(RYU, barbeiro_ryu).get(f"{BOOKINGS}/{nova['id']}").json()["id"] == nova["id"]


def test_cliente_sem_sessao_ou_com_token_nao_le_pelas_rotas_da_equipe(
    ryu: Tenant, cliente_ryu: User, guile: Professional, corte: Service
) -> None:
    reserva = reservar(Api(RYU), guile, corte)
    urls = [BOOKINGS, f"{BOOKINGS}/{reserva['id']}"]

    for url in urls:
        assert Api(RYU).get(url).status_code in (401, 403)
        assert Api(RYU, cliente_ryu).get(url).status_code in (401, 403)
        # O token não é credencial destas rotas, em nenhum lugar onde alguém tentaria.
        com_token = Api(RYU).client.get(
            f"{url}?token={reserva['token']}",
            HTTP_HOST=RYU,
            HTTP_AUTHORIZATION=f"Bearer {reserva['token']}",
        )
        assert com_token.status_code in (401, 403)


def test_link_nao_expoe_perfil_existente(
    cliente_ryu: User, guile: Professional, corte: Service, dono_ryu: User
) -> None:
    api = Api(RYU)
    criada = reservar(api, guile, corte, name="Apelido")
    url = por_token(criada["token"])
    leitura = api.get(url)
    nova = api.post(url + "/reschedule", {"start": horario(30)})
    assert nova.status_code == 201
    vigente = api.get(por_token(nova.json()["token"]))
    cancelada = api.post(url + "/cancel", None)
    assert leitura.status_code == vigente.status_code == cancelada.status_code == 200
    for dados in (criada, leitura.json(), nova.json(), vigente.json(), cancelada.json()):
        assert "customer" not in dados
        assert cliente_ryu.name not in str(dados) and TELEFONE not in str(dados)
    cliente_ryu.refresh_from_db()
    assert cliente_ryu.name == "Chun-Li"
    detalhe = Api(RYU, dono_ryu).get(f"{BOOKINGS}/{criada['id']}")
    assert detalhe.json()["customer"] == {"name": "Chun-Li", "phone": TELEFONE}


def test_criacao_com_chave_nao_ressuscita_reserva_cancelada(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    api = Api(RYU)
    api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    criada = reservar(api, guile, corte)
    replay = api.post(BOOKINGS, pedido(guile, corte))
    assert replay.status_code == 200 and replay.json()["token"] is None
    conflito = api.post(BOOKINGS, pedido(guile, corte, start=horario(30)))
    assert conflito.status_code == 409 and conflito.json()["code"] == "operacao_divergente"
    assert Api(RYU).post(por_token(criada["token"], "/cancel"), None).status_code == 200
    tardia = api.post(BOOKINGS, pedido(guile, corte))
    assert tardia.status_code == 409 and tardia.json()["code"] == "reserva_alterada"
    with tenant_context(ryu):
        assert Booking.objects.count() == 1
        assert Booking.objects.get().status == BookingStatus.CANCELLED
    api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    assert reservar(api, guile, corte)["id"] != criada["id"]


def test_confirmacao_antiga_nao_altera_sucessora(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    api = Api(RYU)
    criada = reservar(api, guile, corte)
    url = por_token(criada["token"])
    api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    api.client.defaults["HTTP_BOOKING_ID"] = str(criada["id"])
    dados = {"start": horario(30)}
    nova = api.post(url + "/reschedule", dados)
    assert nova.status_code == 201
    assert api.post(url + "/reschedule", dados).json() == nova.json()
    atrasada = Api(RYU)
    atrasada.client.defaults["HTTP_BOOKING_ID"] = str(criada["id"])
    for acao, corpo in (("/cancel", None), ("/reschedule", {"start": horario(60)})):
        recusada = atrasada.post(url + acao, corpo)
        assert recusada.status_code == 409 and recusada.json()["code"] == "reserva_alterada"
    # Sem cabeçalho, o reenvio para o mesmo horário também não cria outro elo.
    assert Api(RYU).post(url + "/reschedule", dados).json() == nova.json()
    with tenant_context(ryu):
        assert Booking.objects.count() == 2
    terceira = Api(RYU).post(url + "/reschedule", {"start": horario(60)})
    assert terceira.status_code == 201
    assert api.post(url + "/reschedule", dados).status_code == 409
    assert api.get(url).json()["id"] == terceira.json()["id"]
    api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    api.client.defaults["HTTP_BOOKING_ID"] = str(terceira.json()["id"])
    assert api.post(url + "/cancel", None).status_code == 200
    assert api.post(url + "/cancel", None).status_code == 200


def test_chave_invalida_e_falha_nao_deixam_operacao(
    ryu: Tenant, guile: Professional, corte: Service
) -> None:
    api = Api(RYU)
    api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = "invalido"
    assert api.post(BOOKINGS, pedido(guile, corte)).status_code == 400
    api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    assert api.post(BOOKINGS, pedido(guile, corte, start=horario(-60))).status_code == 409
    criada = reservar(api, guile, corte)
    api.client.defaults["HTTP_BOOKING_ID"] = "0"
    assert api.post(por_token(criada["token"], "/cancel"), None).status_code == 400
    with tenant_context(ryu):
        assert BookingOperation.objects.count() == 1 and Booking.objects.get().is_active


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("apos_validar", [False, True])
def test_primeiro_cadastro_em_duas_agendas(
    ryu: Tenant,
    guile: Professional,
    zangief: Professional,
    corte: Service,
    monkeypatch: pytest.MonkeyPatch,
    apos_validar: bool,
) -> None:
    # A agenda B já leu que o cliente não existe. A grava antes ou depois de B validar.
    aguardando, confirmou = Event(), Event()
    validar = User.full_clean

    def intercalar(user: User, *args: Any, **kwargs: Any) -> None:
        if user.name == "Segundo":
            if apos_validar:
                validar(user, *args, **kwargs)
            aguardando.set()
            assert confirmou.wait(10)
            if apos_validar:
                return
        validar(user, *args, **kwargs)

    monkeypatch.setattr(User, "full_clean", intercalar)

    def agendar() -> int:
        try:
            return int(reservar(Api(RYU), zangief, corte, start=horario(60), name="Segundo")["id"])
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        segunda = pool.submit(agendar)
        try:
            assert aguardando.wait(10)
            primeira = reservar(Api(RYU), guile, corte)
        finally:
            confirmou.set()
        assert segunda.result(timeout=10) != primeira["id"]
    cliente = User.objects.get(tenant=ryu, phone=TELEFONE)
    assert cliente.name == "Chun-Li"
    with tenant_context(ryu):
        assert Booking.objects.filter(customer=cliente).count() == 2


@pytest.mark.django_db(transaction=True)
def test_mesma_operacao_concorrente_em_agendas_diferentes(
    ryu: Tenant, guile: Professional, zangief: Professional, corte: Service
) -> None:
    chave = str(uuid4())
    inicio = Barrier(2)

    def agendar(profissional: Professional) -> int:
        try:
            api = Api(RYU)
            api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = chave
            inicio.wait(10)
            return int(api.post(BOOKINGS, pedido(profissional, corte)).status_code)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(agendar, (guile, zangief))) == [201, 409]
    with tenant_context(ryu):
        assert BookingOperation.objects.get().booking_id == Booking.objects.get().pk


def test_operacoes_sao_isoladas_por_barbearia(
    ryu: Tenant, ken: Tenant, guile: Professional, corte: Service
) -> None:
    chave = uuid4()
    api = Api(RYU)
    api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(chave)
    primeira = reservar(api, guile, corte)
    with tenant_context(ken):
        profissional = Professional.objects.create(display_name="Ken")
        servico = Service.objects.create(name="Corte", duration_minutes=30, price="35.00")
        Availability.objects.create(
            professional=profissional, weekday=0, start=time(9), end=time(12)
        )
        outra = Api(KEN)
        outra.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(chave)
        segunda = reservar(outra, profissional, servico)
        assert BookingOperation.objects.get(key=chave).booking_id == segunda["id"]
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "UPDATE scheduling_bookingoperation SET booking_id=%s WHERE tenant_id=%s",
                [primeira["id"], ken.pk],
            )
    with tenant_context(ryu):
        assert BookingOperation.objects.get(key=chave).booking_id == primeira["id"]


def test_falha_ao_registrar_operacao_reverte_conta_e_reserva(
    ryu: Tenant, guile: Professional, corte: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    def falhar(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("falha simulada no registro")

    api = Api(RYU)
    api.client.defaults["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    with monkeypatch.context() as alteracao:
        alteracao.setattr(BookingOperation, "save", falhar)
        with pytest.raises(RuntimeError, match="falha simulada no registro"):
            reservar(api, guile, corte)
    with tenant_context(ryu):
        assert not Booking.objects.exists()
        assert not BookingOperation.objects.exists()
        assert not User.objects.filter(tenant=ryu, phone=TELEFONE).exists()
    assert reservar(api, guile, corte)["status"] == "confirmed"

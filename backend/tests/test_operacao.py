"""Operação (#20, ADR 0004): redação do token nos logs, formato JSON e configuração da fila."""

import json
import logging

import pytest
from django.conf import settings

from config.celery import FILA_MORTA, app
from core.logs import FormatadorJson, RedigeToken, redigir
from core.tasks import ping

TOKEN = "MTIzOjE.aBc-DeF_ghI:xyz"  # noqa: S105 (token de exemplo, não é senha)
URL_TOKEN = f'GET "https://ryu.exemplo.com.br/r/{TOKEN}" 200'
URL_REDIGIDA = 'GET "https://ryu.exemplo.com.br/r/<redigido>" 200'


@pytest.mark.parametrize(
    ("caminho", "esperado"),
    [
        (f"/api/v1/bookings/r/{TOKEN}", "/api/v1/bookings/r/<redigido>"),
        (f"/api/v1/bookings/r/{TOKEN}/cancel", "/api/v1/bookings/r/<redigido>/cancel"),
        (f"/api/v1/bookings/r/{TOKEN}?x=1", "/api/v1/bookings/r/<redigido>?x=1"),
        (f"/r/{TOKEN}", "/r/<redigido>"),
        (URL_TOKEN, URL_REDIGIDA),
        ("/api/v1/bookings/12/cancel", "/api/v1/bookings/12/cancel"),
        ("/api/v1/slots?service=1", "/api/v1/slots?service=1"),
    ],
)
def test_redigir_troca_so_o_token(caminho: str, esperado: str) -> None:
    assert redigir(caminho) == esperado


def _registro(msg: str, *args: object) -> logging.LogRecord:
    return logging.LogRecord("teste", logging.WARNING, __file__, 1, msg, args, None)


def test_filtro_redige_a_mensagem_interpolada_e_nunca_descarta() -> None:
    registro = _registro("Not Found: %s", f"/api/v1/bookings/r/{TOKEN}")

    assert RedigeToken().filter(registro) is True
    assert registro.getMessage() == "Not Found: /api/v1/bookings/r/<redigido>"
    assert TOKEN not in registro.getMessage()


def test_filtro_redige_o_traceback_para_o_formatador_de_texto() -> None:
    try:
        raise ValueError(f"falhou em /api/v1/bookings/r/{TOKEN}")
    except ValueError:
        import sys

        registro = _registro("erro")
        registro.exc_info = sys.exc_info()
    registro.stack_info = f"Stack:\n  File x, in y\n    abrir('/r/{TOKEN}')"

    assert RedigeToken().filter(registro) is True
    texto = logging.Formatter("%(levelname)s %(message)s").format(registro)

    assert "ValueError" in texto
    assert "/api/v1/bookings/r/<redigido>" in texto
    assert "/r/<redigido>" in texto
    assert TOKEN not in texto


def test_broker_url_percent_encoda_as_credenciais(monkeypatch: pytest.MonkeyPatch) -> None:
    from config.settings.base import _broker_url

    monkeypatch.delenv("CELERY_BROKER_URL", raising=False)
    monkeypatch.setenv("RABBITMQ_USER", "barber")
    monkeypatch.setenv("RABBITMQ_PASSWORD", "a/b@c%d:e")
    monkeypatch.setenv("RABBITMQ_VHOST", "barber/hml")

    assert _broker_url() == "amqp://barber:a%2Fb%40c%25d%3Ae@rabbitmq:5672/barber%2Fhml"

    monkeypatch.setenv("CELERY_BROKER_URL", "amqp://x:y@z:5672/w")
    assert _broker_url() == "amqp://x:y@z:5672/w"


def test_formatador_json_uma_linha_com_token_redigido_ate_no_traceback() -> None:
    try:
        raise ValueError(f"falhou em /api/v1/bookings/r/{TOKEN}")
    except ValueError:
        import sys

        registro = _registro("erro em %s", f"/r/{TOKEN}")
        registro.exc_info = sys.exc_info()

    linha = FormatadorJson().format(registro)

    assert "\n" not in linha
    dados = json.loads(linha)
    assert dados["level"] == "WARNING"
    assert dados["logger"] == "teste"
    assert dados["message"] == "erro em /r/<redigido>"
    assert "ValueError" in dados["exc_info"]
    assert TOKEN not in linha


def test_logging_do_django_aplica_o_filtro_no_console() -> None:
    console = settings.LOGGING["handlers"]["console"]
    assert console["filters"] == ["redige_token"]
    assert settings.LOGGING["filters"]["redige_token"]["()"] == "core.logs.RedigeToken"


def test_fila_segue_a_adr_0004() -> None:
    conf = app.conf
    assert conf.task_acks_late is True
    assert conf.task_reject_on_worker_lost is True
    assert conf.worker_prefetch_multiplier == 1
    assert conf.result_backend is None
    assert conf.task_ignore_result is True
    assert conf.task_default_queue == "default"
    assert conf.accept_content == ["json"]
    assert conf.worker_hijack_root_logger is False

    filas = {fila.name: fila for fila in conf.task_queues}
    assert set(filas) == {"default", "messaging", "agent"}
    for fila in filas.values():
        assert fila.durable is True
        assert fila.queue_arguments["x-queue-type"] == "quorum"
        assert fila.queue_arguments["x-dead-letter-exchange"] == FILA_MORTA.exchange.name
        assert fila.queue_arguments["x-dead-letter-routing-key"] == FILA_MORTA.routing_key
        assert fila.queue_arguments["x-delivery-limit"] >= 1
    assert conf.task_routes["messaging.*"] == {"queue": "messaging"}
    assert conf.task_routes["agent.*"] == {"queue": "agent"}


def test_ping_e_registrada_e_roda_sem_broker() -> None:
    assert ping.name == "core.ping"
    assert ping.name in app.tasks
    assert ping.apply(kwargs={"tenant_id": 1}).get() == "pong"

"""App do Celery (ADR 0004): RabbitMQ como broker, filas `default`, `messaging` e `agent`.

`DJANGO_SETTINGS_MODULE` vem do ambiente (o compose define; em dev, exporte antes de rodar
`celery -A config worker`). A configuração fica nas settings, prefixo `CELERY_`.
"""

from typing import Any

from celery import Celery
from celery.signals import worker_ready
from kombu import Exchange, Queue

app = Celery("barber")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

# Para onde o RabbitMQ manda a mensagem que estourou o `x-delivery-limit` das filas de
# trabalho. Só um worker declara as filas que consome, então esta é declarada aqui, na
# subida de qualquer worker, para a dead-letter nunca cair no vazio.
FILA_MORTA = Queue(
    "dead",
    Exchange("dead", type="direct", durable=True),
    routing_key="dead",
    durable=True,
    queue_arguments={"x-queue-type": "quorum"},
)


@worker_ready.connect
def declarar_fila_morta(**kwargs: Any) -> None:
    with app.connection_for_write() as conexao:
        FILA_MORTA(conexao.default_channel).declare()

"""Tasks de infraestrutura. A primeira task de negócio (liberar `pending_payment` vencida)
entra com o Pix, na v0.4."""

from celery import shared_task


@shared_task(name="core.ping")
def ping(tenant_id: int | None = None) -> str:
    """Prova a fila de ponta a ponta na hml (ADR 0004 e critério da #20): publicada na
    `default`, consumida pelo worker, sem efeito nenhum, então repetir é inofensivo."""
    return "pong"

"""Logs: redação do token da reserva e formato JSON (ADR 0004 e docs/repo-publico.md).

`/api/v1/bookings/r/<token>` e a rota `/r/<token>` da SPA são a chave do cliente para a
própria reserva: quem lê um log com o caminho inteiro abre, cancela e remarca o horário.
Nenhuma linha sai do processo com o token: o filtro reescreve a mensagem de todo registro
e o formatador JSON redige cada campo antes de serializar (inclusive o traceback).
"""

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

# O token é o único segmento depois de `r/`; para até barra, `?`, `#`, espaço ou aspas.
TOKEN_NO_CAMINHO = re.compile(r"(/(?:api/v1/bookings/)?r/)[^/?#\s\"']+")
REDIGIDO = r"\1<redigido>"


def redigir(texto: str) -> str:
    return TOKEN_NO_CAMINHO.sub(REDIGIDO, texto)


class RedigeToken(logging.Filter):
    """Troca o token pelo marcador na mensagem já interpolada; nunca descarta registro."""

    def filter(self, record: logging.LogRecord) -> bool:
        mensagem = record.getMessage()
        redigida = redigir(mensagem)
        if redigida != mensagem:
            record.msg = redigida
            record.args = ()
        return True


class FormatadorJson(logging.Formatter):
    """Uma linha JSON por registro, para o stdout do container."""

    def format(self, record: logging.LogRecord) -> str:
        dados: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, tz=UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": redigir(record.getMessage()),
        }
        # A redação é por campo, antes de serializar: feita no JSON pronto ela engoliria a
        # barra de escape de uma aspa (`\"`) colada ao token e quebraria a linha.
        if record.exc_info:
            dados["exc_info"] = redigir(self.formatException(record.exc_info))
        if record.stack_info:
            dados["stack_info"] = redigir(self.formatStack(record.stack_info))
        # Campos que o gunicorn e o Celery põem no registro (status, método, task_id…).
        for chave in ("status_code", "request_id", "task_id", "task_name"):
            if hasattr(record, chave):
                valor = getattr(record, chave)
                dados[chave] = redigir(valor) if isinstance(valor, str) else valor
        return json.dumps(dados, ensure_ascii=False, default=str)

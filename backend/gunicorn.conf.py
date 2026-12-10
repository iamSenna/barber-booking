"""Gunicorn da api em hml/prod (ADR 0004). Só o proxy do compose chega aqui.

Log de acesso e de erro em JSON, com o token da reserva redigido (core.logs), pela mesma
razão do Django: o caminho `/api/v1/bookings/r/<token>` não pode aparecer em log nenhum.
Sem `accesslog`: com `logconfig_dict` o gunicorn emite o acesso pelo logger
`gunicorn.access`, e um `accesslog` a mais duplicaria a linha.
"""

import os

bind = "0.0.0.0:8000"
workers = int(os.environ.get("GUNICORN_WORKERS", "3"))
threads = int(os.environ.get("GUNICORN_THREADS", "2"))
worker_class = "gthread"
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "30"))
graceful_timeout = 30
keepalive = 5
# Recicla o processo de vez em quando: protege de vazamento lento de memória na VM.
max_requests = 1000
max_requests_jitter = 100
# A api só é alcançada pelo proxy na rede do compose; os cabeçalhos X-Forwarded-* vêm dele.
forwarded_allow_ips = "*"
# Sem referer nem user-agent: o referer da SPA carrega `/r/<token>`.
access_log_format = '%(h)s "%(r)s" %(s)s %(b)s %(M)sms'

logconfig_dict = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redige_token": {"()": "core.logs.RedigeToken"}},
    "formatters": {"json": {"()": "core.logs.FormatadorJson"}},
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "filters": ["redige_token"],
            "formatter": "json",
        }
    },
    "loggers": {
        "gunicorn.error": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "gunicorn.access": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}

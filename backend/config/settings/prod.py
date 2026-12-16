"""Produção e homologação: atrás de um proxy que termina o TLS.

Passa em `manage.py check --deploy`, exceto o aviso de HSTS preload (security.W021),
que fica desligado até o domínio estar estável (é difícil de desfazer).
"""

import os

from .base import *  # noqa: F403
from .base import DATABASES, LOGGING, MIDDLEWARE, env_bool, env_int, env_list

DEBUG = False
# Sem padrão: em prod os hosts precisam ser informados.
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS", "")

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", True)
# O health é chamado pelo proxy e pelo orquestrador sem TLS, direto no container.
SECURE_REDIRECT_EXEMPT = [r"^api/v1/health$"]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# Começa em 1 h; sobe para 1 ano quando o domínio estiver estável.
SECURE_HSTS_SECONDS = env_int("DJANGO_SECURE_HSTS_SECONDS", 3600)
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = env_bool("DJANGO_SECURE_HSTS_PRELOAD", False)

# ADR 0004: a aplicação só fala com o PgBouncer em `transaction` pooling, então nenhuma
# conexão persistente nem cursor do lado do servidor (ambos assumem sessão própria).
# A sonda da API espera 5 s. Sem limite, a conexão pode ficar presa no PgBouncer
# durante a indisponibilidade do PostgreSQL.
DATABASES["default"]["OPTIONS"] = {"connect_timeout": 3}
DATABASES["default"]["CONN_MAX_AGE"] = env_int("DJANGO_CONN_MAX_AGE", 0)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True

API_DOCS_ENABLED = env_bool("DJANGO_API_DOCS_ENABLED", False)

# Estáticos do admin coletados na imagem (Dockerfile) e servidos pelo whitenoise com hash no
# nome e compressão (ADR 0004: nada de volume compartilhado com o proxy). Só em prod: em
# dev e nos testes o runserver serve dos finders e não existe o diretório coletado.
MIDDLEWARE.insert(
    MIDDLEWARE.index("django.middleware.security.SecurityMiddleware") + 1,
    "whitenoise.middleware.WhiteNoiseMiddleware",
)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# Uma linha JSON por registro no stdout (ADR 0004), token da reserva redigido (core.logs).
LOGGING["handlers"]["console"]["formatter"] = "json"
LOGGING["root"]["level"] = os.environ.get("DJANGO_LOG_LEVEL", "WARNING")

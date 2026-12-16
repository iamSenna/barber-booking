"""Settings comuns a todos os ambientes. dev.py e prod.py partem daqui."""

import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

from kombu import Exchange, Queue

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def env_bool(name: str, default: bool) -> bool:
    return os.environ.get(name, "1" if default else "0") == "1"


def env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def env_list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = False
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,.localhost,127.0.0.1")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "rest_framework",
    "drf_spectacular",
    "core",
    "tenants",
    "accounts",
    "catalog",
    "scheduling",
    "messaging",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # prod.py insere aqui o whitenoise (estáticos do admin pela própria api, ADR 0004).
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    # Depois do CommonMiddleware (host já validado) e antes da autenticação.
    "tenants.middleware.TenantMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Logo depois do usuário resolvido: sessão de outro tenant (ou de plataforma em host de
    # tenant) é encerrada e a requisição segue anônima (ADR 0003, item 4).
    "accounts.middleware.TenantSessionMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# Conta por barbearia (ADR 0003): User custom desde a primeira migration, login por telefone
# e senha dentro do tenant do host.
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["accounts.backends.TenantPhoneBackend"]
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
        "OPTIONS": {"user_attributes": ("phone", "name")},
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Sessão e CSRF presos ao host exato: nunca definir SESSION_COOKIE_DOMAIN nem
# CSRF_COOKIE_DOMAIN, para o navegador não mandar o cookie de ryu.<base> para outra.<base>.
SESSION_COOKIE_DOMAIN = None
CSRF_COOKIE_DOMAIN = None
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
# A SPA lê o cookie csrftoken para mandar X-CSRFToken.
CSRF_COOKIE_HTTPONLY = False
CSRF_HEADER_NAME = "HTTP_X_CSRFTOKEN"

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES: dict[str, dict[str, Any]] = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.environ.get("POSTGRES_HOST", "postgres"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        "NAME": os.environ["POSTGRES_DB"],
        "USER": os.environ["POSTGRES_USER"],
        "PASSWORD": os.environ["POSTGRES_PASSWORD"],
    }
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": os.environ.get("REDIS_URL", "redis://redis:6379/0"),
        # Redis que aceita conexão e para de responder levantaria o erro só no timeout do
        # sistema; com estes limites o throttle cai no fail-open em segundos, não em minutos.
        "OPTIONS": {
            "socket_connect_timeout": float(os.environ.get("REDIS_CONNECT_TIMEOUT", "1")),
            "socket_timeout": float(os.environ.get("REDIS_SOCKET_TIMEOUT", "2")),
        },
    }
}

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Fechado por padrão: cada view pública (health, csrf, login, agendamento) libera o acesso
# explicitamente. Sessão do Django é a única autenticação da web (token fica para o app).
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Só as views que declaram throttles usam isto: o login do painel e a criação pública de
    # reserva (por IP e por telefone, ADR 0005 item 5). Turnstile entra com a tela (#17).
    "DEFAULT_THROTTLE_RATES": {
        "auth.login": os.environ.get("AUTH_LOGIN_RATE", "10/min"),
        "bookings.ip": os.environ.get("BOOKINGS_IP_RATE", "20/min"),
        "bookings.phone": os.environ.get("BOOKINGS_PHONE_RATE", "5/min"),
    },
    # Quantos proxies confiáveis há entre a internet e a api (ADR 0004: proxy TLS, e o
    # cloudflared na frente dele). Os limites por IP leem `X-Forwarded-For` de trás para a
    # frente esse número de saltos; 0 (dev, sem proxy) usa `REMOTE_ADDR`. Sem isso, atrás do
    # proxy todos os clientes dividiriam um IP só, ou um cliente forjaria o próprio.
    "NUM_PROXIES": int(os.environ.get("NUM_PROXIES", "0")),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "barber-booking API",
    "DESCRIPTION": "Agendamento online para barbearias.",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "ENUM_NAME_OVERRIDES": {
        "HealthStateEnum": "core.views.CHECK_STATES",
        "BookingStatusEnum": "scheduling.models.BookingStatus.choices",
        "BookingSourceEnum": "scheduling.models.BookingSource.choices",
    },
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
        "core.openapi.documentar_retry_after",
    ],
}

# Rotas /api/v1/schema e /api/v1/docs. Desligadas em prod salvo pedido explícito.
API_DOCS_ENABLED = True

# Multi-tenant pelo host (ADR 0002): `ryu.<base>` resolve o tenant `ryu`; o próprio domínio
# base, IPs e rótulos reservados são hosts da plataforma (sem tenant).
TENANT_BASE_DOMAINS = env_list("TENANT_BASE_DOMAINS", "localhost,127.0.0.1")
# Caminhos que respondem em qualquer host, sem resolver tenant.
TENANT_EXEMPT_PATHS = ["/api/v1/health"]

# Todo registro passa pela redação do token da reserva (core.logs, docs/repo-publico.md);
# prod troca o formatador por JSON.
LOGGING: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redige_token": {"()": "core.logs.RedigeToken"}},
    "formatters": {
        "texto": {"format": "%(levelname)s %(name)s %(message)s"},
        "json": {"()": "core.logs.FormatadorJson"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "filters": ["redige_token"],
            "formatter": "texto",
        }
    },
    "root": {"handlers": ["console"], "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO")},
}


# Fila (ADR 0004): RabbitMQ, filas quorum duráveis `default`, `messaging` e `agent`, um
# worker por fila (`celery -A config worker -Q default`), `acks_late` com prefetch 1 (uma
# task longa não se perde quando o worker morre) e nenhum result backend: o estado de todo
# job vive no Postgres. Depois de `x-delivery-limit` entregas a mensagem vai para a fila
# `dead` (declarada em config.celery). Toda task é idempotente e recebe `tenant_id`.
def _broker_url() -> str:
    """`CELERY_BROKER_URL` pronta, ou montada de RABBITMQ_* com cada parte percent-encoded.

    O compose de hml/prod passa as partes separadas (infra/compose.yaml): uma senha com `/`,
    `@` ou `%` entraria crua na URL e o Kombu a leria como sintaxe.
    """
    pronta = os.environ.get("CELERY_BROKER_URL")
    if pronta:
        return pronta
    usuario = quote(os.environ.get("RABBITMQ_USER", "barber"), safe="")
    senha = quote(os.environ.get("RABBITMQ_PASSWORD", "barber"), safe="")
    host = os.environ.get("RABBITMQ_HOST", "rabbitmq")
    porta = os.environ.get("RABBITMQ_PORT", "5672")
    vhost = quote(os.environ.get("RABBITMQ_VHOST", "barber"), safe="")
    return f"amqp://{usuario}:{senha}@{host}:{porta}/{vhost}"


CELERY_BROKER_URL = _broker_url()
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_TRANSPORT_OPTIONS = {"confirm_publish": True}
CELERY_RESULT_BACKEND = None
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_SOFT_TIME_LIMIT = env_int("CELERY_TASK_SOFT_TIME_LIMIT", 90)
CELERY_TASK_TIME_LIMIT = env_int("CELERY_TASK_TIME_LIMIT", 120)
# O log do worker segue o LOGGING acima (redação e JSON), não o formato próprio do Celery.
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_DEFAULT_QUEUE_TYPE = "quorum"
CELERY_TASK_DELIVERY_LIMIT = env_int("CELERY_TASK_DELIVERY_LIMIT", 5)


def _fila(nome: str) -> Queue:
    return Queue(
        nome,
        Exchange(nome, type="direct", durable=True),
        routing_key=nome,
        durable=True,
        queue_arguments={
            "x-queue-type": "quorum",
            "x-delivery-limit": CELERY_TASK_DELIVERY_LIMIT,
            "x-dead-letter-exchange": "dead",
            "x-dead-letter-routing-key": "dead",
        },
    )


CELERY_TASK_QUEUES = (_fila("default"), _fila("messaging"), _fila("agent"))
CELERY_TASK_ROUTES = {
    "messaging.*": {"queue": "messaging"},
    "agent.*": {"queue": "agent"},
}

# Configuração externa. Sem vínculos, o painel continua no fluxo manual.
MESSAGING_URL = os.environ.get("MESSAGING_URL", "")
MESSAGING_CHANNELS_SECRET = os.environ.get("MESSAGING_CHANNELS_SECRET", "[]")
CELERY_BEAT_SCHEDULE = {
    "messaging-recovery": {"task": "messaging.sweep", "schedule": 15.0},
}
CUSTOMER_CODE_KEY = os.environ.get("CUSTOMER_CODE_KEY", "")
CUSTOMER_VERIFICATION_REQUIRED = True
REMINDER_HOURS = 2 if env_bool("REMINDERS_ENABLED", False) else 0
CELERY_BEAT_SCHEDULE["messaging-maintenance"] = {"task": "messaging.maintenance", "schedule": 60.0}

# Lista explícita de barbearias habilitadas. Custos em milionésimos da moeda do contrato.
AGENT_TENANTS = env_list("AGENT_TENANTS", "")
AGENT_MODEL = os.environ.get("AGENT_MODEL", "local-pt")
AGENT_ENDPOINT = os.environ.get("AGENT_ENDPOINT", "")
AGENT_API_KEY = os.environ.get("AGENT_API_KEY", "")
AGENT_INPUT_RATE = env_int("AGENT_INPUT_RATE", 0)
AGENT_OUTPUT_RATE = env_int("AGENT_OUTPUT_RATE", 0)
AGENT_CHAT_BUDGET = env_int("AGENT_CHAT_BUDGET", 0)
AGENT_SHOP_BUDGET = env_int("AGENT_SHOP_BUDGET", 0)
AGENT_CHAT_TURNS = env_int("AGENT_CHAT_TURNS", 30)
AGENT_SHOP_TURNS = env_int("AGENT_SHOP_TURNS", 1000)
CELERY_BEAT_SCHEDULE["agent-recovery"] = {"task": "agent.sweep", "schedule": 10.0}

# As três variáveis devem estar vazias ou definir uma janela completa.
PILOT_PHONE = os.environ.get("PILOT_PHONE", "")
PILOT_START = os.environ.get("PILOT_START", "")
PILOT_END = os.environ.get("PILOT_END", "")

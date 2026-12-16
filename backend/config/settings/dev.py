"""Desenvolvimento local (compose), testes e CI."""

from .base import *  # noqa: F403
from .base import REST_FRAMEWORK, env_bool

DEBUG = env_bool("DJANGO_DEBUG", True)

REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"] = [
    "rest_framework.renderers.JSONRenderer",
    "rest_framework.renderers.BrowsableAPIRenderer",
]

# Somente a demonstração sem canal permite reservar antes da verificação.
CUSTOMER_VERIFICATION_REQUIRED = False

"""Testes e CI: dev mais os apps que só existem para testar (ex.: um model de negócio
mínimo para provar o isolamento do `TenantModel`)."""

from .dev import *  # noqa: F403
from .dev import INSTALLED_APPS

INSTALLED_APPS = [*INSTALLED_APPS, "tests.testapp"]

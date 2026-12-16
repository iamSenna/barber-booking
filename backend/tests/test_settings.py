"""As settings de prod carregam e passam no check --deploy do Django."""

import os
import re
import subprocess
import sys
from pathlib import Path

from django.core.management.utils import get_random_secret_key

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Desligado de propósito (ver config/settings/prod.py).
AVISOS_ACEITOS = {"security.W021"}


def test_prod_passa_no_check_deploy() -> None:
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "config.settings.prod",
        # O check --deploy reprova chaves curtas ou previsíveis como a de dev.
        "DJANGO_SECRET_KEY": get_random_secret_key(),
        "DJANGO_ALLOWED_HOSTS": "api.exemplo.com.br",
    }

    result = subprocess.run(  # noqa: S603
        [sys.executable, "manage.py", "check", "--deploy"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    saida = result.stdout + result.stderr
    assert result.returncode == 0, saida
    avisos = set(re.findall(r"\(([a-z_]+\.[WE]\d+)\)", saida))
    assert avisos <= AVISOS_ACEITOS, saida


def test_health_de_producao_aceita_as_sondas_do_compose() -> None:
    """Usa o exemplo real e o middleware de produção, inclusive a validação do Host."""
    exemplo = BACKEND_DIR.parent / "infra" / "hml.env.example"
    valores = dict(
        linha.split("=", 1)
        for linha in exemplo.read_text().splitlines()
        if linha.startswith(("DJANGO_ALLOWED_HOSTS=", "TENANT_BASE_DOMAINS="))
    )
    script = """
import django
django.setup()
from django.conf import settings
from django.test import Client
from core.views import CHECKS

# Acesso às dependências é coberto em test_health. Aqui isolamos o caminho das sondas.
assert 0 < settings.DATABASES["default"]["OPTIONS"]["connect_timeout"] < 5
CHECKS.update(database=lambda: None, cache=lambda: None)
cliente = Client()
for host in ("localhost:8000", "localhost"):
    resposta = cliente.get("/api/v1/health", HTTP_HOST=host)
    assert resposta.status_code == 200 and resposta.json()["status"] == "ok", host
assert cliente.get("/api/v1/health", HTTP_HOST="externo.invalid").status_code == 400
"""
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script],
        cwd=BACKEND_DIR,
        env={**os.environ, **valores, "DJANGO_SETTINGS_MODULE": "config.settings.prod"},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

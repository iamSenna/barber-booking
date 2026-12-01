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

"""OpenAPI gerado pelo drf-spectacular, válido e sem warnings."""

import json
from pathlib import Path

import pytest
from django.core.management import call_command
from django.test import Client


def test_schema_sem_warnings(tmp_path: Path) -> None:
    arquivo = tmp_path / "schema.json"

    # --fail-on-warn faz o comando sair com erro se o spectacular emitir qualquer warning.
    call_command(
        "spectacular",
        "--validate",
        "--fail-on-warn",
        "--format",
        "openapi-json",
        "--file",
        str(arquivo),
    )

    schema = json.loads(arquivo.read_text())
    assert "/api/v1/health" in schema["paths"]


@pytest.mark.django_db
def test_rotas_de_docs_respondem(client: Client) -> None:
    assert client.get("/api/v1/schema").status_code == 200
    assert client.get("/api/v1/docs").status_code == 200

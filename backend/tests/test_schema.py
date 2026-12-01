"""OpenAPI gerado pelo drf-spectacular, válido, sem warnings e igual ao que o front usa."""

import json
from pathlib import Path

import pytest
from django.core.management import call_command
from django.test import Client

# Cópia do OpenAPI que gera o cliente TS (`frontend/src/api/schema.d.ts`). Mudou a API,
# roda `make openapi` e commita os dois; senão o build do front fica para trás sem avisar.
OPENAPI_DO_FRONT = Path(__file__).resolve().parents[2] / "frontend" / "openapi.json"


def gerar_schema(arquivo: Path) -> dict[str, object]:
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
    schema: dict[str, object] = json.loads(arquivo.read_text())
    return schema


def test_schema_sem_warnings(tmp_path: Path) -> None:
    schema = gerar_schema(tmp_path / "schema.json")

    paths = schema["paths"]
    assert isinstance(paths, dict)
    assert {"/api/v1/health", "/api/v1/tenant", "/api/v1/auth/login"} <= paths.keys()


def test_openapi_do_front_esta_atualizado(tmp_path: Path) -> None:
    gerado = gerar_schema(tmp_path / "schema.json")
    commitado = json.loads(OPENAPI_DO_FRONT.read_text())

    assert commitado == gerado, "frontend/openapi.json desatualizado: rode `make openapi`"


@pytest.mark.django_db
def test_rotas_de_docs_respondem(client: Client) -> None:
    assert client.get("/api/v1/schema").status_code == 200
    assert client.get("/api/v1/docs").status_code == 200

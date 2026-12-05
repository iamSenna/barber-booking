"""Ajustes no schema OpenAPI depois de gerado (`SPECTACULAR_SETTINGS["POSTPROCESSING_HOOKS"]`)."""

from typing import Any

RETRY_AFTER = {
    "description": "Segundos até poder tentar de novo.",
    "schema": {"type": "integer", "minimum": 1},
}


def documentar_retry_after(result: dict[str, Any], **_: Any) -> dict[str, Any]:
    """Toda resposta 429 leva o header `Retry-After` (é o DRF que o manda); o drf-spectacular
    não declara headers por `extend_schema`, então entra aqui para o cliente gerado o conhecer."""
    for caminho in result.get("paths", {}).values():
        for operacao in caminho.values():
            if not isinstance(operacao, dict):
                continue
            resposta = operacao.get("responses", {}).get("429")
            if resposta is not None:
                resposta.setdefault("headers", {})["Retry-After"] = RETRY_AFTER
    return result

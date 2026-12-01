import logging
from collections.abc import Callable

from django.core.cache import cache
from django.db import connection
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

logger = logging.getLogger(__name__)

OK = "ok"
ERROR = "error"
CHECK_STATES = [OK, ERROR]


def check_database() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")


def check_cache() -> None:
    # Um get numa chave inexistente já faz a ida e volta ao Redis.
    cache.get("health:ping")


CHECKS: dict[str, Callable[[], None]] = {
    "database": check_database,
    "cache": check_cache,
}


class HealthChecksSerializer(serializers.Serializer[None]):
    database = serializers.ChoiceField(choices=CHECK_STATES)
    cache = serializers.ChoiceField(choices=CHECK_STATES)


class HealthSerializer(serializers.Serializer[None]):
    status = serializers.ChoiceField(choices=CHECK_STATES)
    checks = HealthChecksSerializer()


class HealthView(APIView):
    """Responde 200 quando o banco e o Redis respondem, 503 quando algum falha."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        summary="Health check",
        responses={200: HealthSerializer, 503: HealthSerializer},
        auth=[],
    )
    def get(self, request: Request) -> Response:
        checks: dict[str, str] = {}
        for name, check in CHECKS.items():
            try:
                check()
            except Exception:
                logger.exception("health check falhou: %s", name)
                checks[name] = ERROR
            else:
                checks[name] = OK

        healthy = all(state == OK for state in checks.values())
        return Response(
            {"status": OK if healthy else ERROR, "checks": checks},
            status=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        )

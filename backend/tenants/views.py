"""A barbearia do host, para a SPA aplicar o tema antes de desenhar qualquer tela (#6)."""

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from core.serializers import DetailSerializer

from .context import current_tenant
from .serializers import TenantSerializer

PLATFORM_HOST = {
    "detail": "Este endereço é da plataforma, não de uma barbearia.",
    "code": "platform_host",
}


class TenantView(APIView):
    """Pública: o cliente ainda não tem conta quando abre o link da barbearia.

    Host de tenant → 200 com slug, nome, fuso e `theme`. Host da plataforma → 404 com
    `code: platform_host`, para a SPA saber que ali não há barbearia. Host desconhecido ou
    tenant inativo nem chega aqui: o middleware responde 404 com `code: tenant_not_found`.
    """

    permission_classes = [AllowAny]

    @extend_schema(
        summary="Barbearia do host",
        responses={200: TenantSerializer, 404: DetailSerializer},
        auth=[],
    )
    def get(self, request: Request) -> Response:
        tenant = current_tenant()
        if tenant is None:
            return Response(PLATFORM_HOST, status=status.HTTP_404_NOT_FOUND)
        return Response(TenantSerializer(tenant).data)

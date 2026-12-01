"""CRUD do catálogo: dono escreve, qualquer um lê os ativos (issue #12).

Sem `destroy`: serviço e profissional são desativados, nunca apagados, porque reservas
(#14) vão apontar para eles.
"""

from typing import Any

from django.db.models import Exists, OuterRef, Prefetch, QuerySet
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, viewsets
from rest_framework.request import Request

from accounts.permissions import OwnerWritesAnyoneReads, is_owner
from tenants.views import tenant_or_404

from .models import Professional, Service, ServiceProfessional
from .serializers import ProfessionalSerializer, ServiceSerializer


class CatalogViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet[Any],
):
    permission_classes = [OwnerWritesAnyoneReads]
    lookup_value_regex = r"\d+"

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        # Host da plataforma é 404 `platform_host` (como `GET /tenant`) em qualquer método,
        # antes da permissão: senão um POST anônimo ali receberia 403.
        tenant_or_404()
        super().initial(request, *args, **kwargs)

    def is_owner(self) -> bool:
        return is_owner(self.request.user)

    def tenant_scoped(self, model: type[Any]) -> QuerySet[Any]:
        """Queryset do tenant do host (`initial()` já garantiu que há um)."""
        if getattr(self, "swagger_fake_view", False):
            vazio: QuerySet[Any] = model.all_tenants.none()
            return vazio
        queryset: QuerySet[Any] = model.objects.all()
        return queryset if self.is_owner() else queryset.filter(is_active=True)


@extend_schema_view(
    list=extend_schema(summary="Profissionais (dono vê todos; público só os ativos)", auth=[]),
    retrieve=extend_schema(summary="Um profissional", auth=[]),
    create=extend_schema(summary="Criar profissional (dono)"),
    update=extend_schema(summary="Editar profissional (dono)"),
    partial_update=extend_schema(summary="Editar parte do profissional (dono)"),
)
class ProfessionalViewSet(CatalogViewSet):
    serializer_class = ProfessionalSerializer

    def get_queryset(self) -> QuerySet[Professional]:
        return self.tenant_scoped(Professional)


@extend_schema_view(
    list=extend_schema(summary="Serviços (dono vê todos; público só os ativos)", auth=[]),
    retrieve=extend_schema(summary="Um serviço", auth=[]),
    create=extend_schema(summary="Criar serviço (dono)"),
    update=extend_schema(summary="Editar serviço (dono)"),
    partial_update=extend_schema(summary="Editar parte do serviço (dono)"),
)
class ServiceViewSet(CatalogViewSet):
    serializer_class = ServiceSerializer

    def get_queryset(self) -> QuerySet[Service]:
        queryset = self.tenant_scoped(Service)
        if getattr(self, "swagger_fake_view", False):
            return queryset
        # `is_restricted` não depende de quem está ativo: um serviço restrito cujos
        # profissionais foram todos desativados continua restrito (ninguém atende).
        queryset = queryset.annotate(
            restricted=Exists(ServiceProfessional.objects.filter(service=OuterRef("pk")))
        )
        if self.is_owner():
            do_dono: QuerySet[Service] = queryset.prefetch_related("professionals")
            return do_dono
        # Público: um profissional desativado some da lista da restrição.
        ativos = Professional.objects.filter(is_active=True)
        publico: QuerySet[Service] = queryset.prefetch_related(
            Prefetch("professionals", queryset=ativos)
        )
        return publico

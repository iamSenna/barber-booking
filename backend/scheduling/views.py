"""CRUD da disponibilidade (issue #13): o dono mexe na agenda de todos, o profissional só
na própria. Leitura pública dos horários é a API de horários livres (#15), não esta."""

from datetime import date
from typing import Any

from django.db.models import QuerySet
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import serializers, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from accounts.models import Role
from accounts.permissions import has_role, is_owner
from catalog.models import Professional
from tenants.views import tenant_or_404

from .models import Availability, AvailabilityException
from .serializers import AvailabilityExceptionSerializer, AvailabilitySerializer

PROFESSIONAL_PARAM = OpenApiParameter(
    "professional", int, description="Só a agenda deste profissional."
)
FROM_PARAM = OpenApiParameter("from", date, description="Da data (inclusive), AAAA-MM-DD.")
TO_PARAM = OpenApiParameter("to", date, description="Até a data (inclusive), AAAA-MM-DD.")


class OwnerOrProfessional(BasePermission):
    message = "Só o dono ou um profissional da barbearia mexem na agenda."

    def has_permission(self, request: Request, view: APIView) -> bool:
        return has_role(request.user, Role.OWNER, Role.PROFESSIONAL)


def _data(request: Request, nome: str) -> date | None:
    valor = request.query_params.get(nome)
    if not valor:
        return None
    try:
        return date.fromisoformat(valor)
    except ValueError:
        raise serializers.ValidationError({nome: "Use uma data AAAA-MM-DD."}) from None


class AgendaViewSet(viewsets.ModelViewSet[Any]):
    permission_classes = [OwnerOrProfessional]
    lookup_value_regex = r"\d+"
    model: type[Availability | AvailabilityException]

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        # Host da plataforma é 404 `platform_host` em qualquer método, antes da permissão.
        tenant_or_404()
        super().initial(request, *args, **kwargs)

    def get_queryset(self) -> QuerySet[Any]:
        if getattr(self, "swagger_fake_view", False):
            vazio: QuerySet[Any] = self.model.all_tenants.none()
            return vazio
        queryset: QuerySet[Any] = self.model.objects.all()
        if not is_owner(self.request.user):
            # Profissional: só a própria agenda (conta sem profissional ligado não vê nada).
            queryset = queryset.filter(professional__user=self.request.user)
        professional = self.request.query_params.get("professional")
        if professional:
            if not professional.isdigit():
                raise serializers.ValidationError({"professional": "Informe o id."})
            queryset = queryset.filter(professional_id=int(professional))
        return queryset

    def _confere_agenda(self, professional: Professional) -> None:
        if not is_owner(self.request.user) and professional.user_id != self.request.user.pk:
            raise PermissionDenied("Só o dono mexe na agenda de outro profissional.")

    def perform_create(self, serializer: serializers.BaseSerializer[Any]) -> None:
        self._confere_agenda(serializer.validated_data["professional"])
        serializer.save()

    def perform_update(self, serializer: serializers.BaseSerializer[Any]) -> None:
        professional = serializer.validated_data.get("professional")
        if professional is not None:
            self._confere_agenda(professional)
        serializer.save()


@extend_schema_view(
    list=extend_schema(
        summary="Semana padrão (dono: todos; profissional: a própria)",
        parameters=[PROFESSIONAL_PARAM],
    ),
    retrieve=extend_schema(summary="Uma janela da semana padrão"),
    create=extend_schema(summary="Criar janela da semana padrão"),
    update=extend_schema(summary="Editar janela"),
    partial_update=extend_schema(summary="Editar parte da janela"),
    destroy=extend_schema(summary="Apagar janela"),
)
class AvailabilityViewSet(AgendaViewSet):
    model = Availability
    serializer_class = AvailabilitySerializer


@extend_schema_view(
    list=extend_schema(
        summary="Exceções por data (dono: todos; profissional: as próprias)",
        parameters=[PROFESSIONAL_PARAM, FROM_PARAM, TO_PARAM],
    ),
    retrieve=extend_schema(summary="Uma exceção"),
    create=extend_schema(summary="Criar exceção (fechar o dia ou janela especial)"),
    update=extend_schema(summary="Editar exceção"),
    partial_update=extend_schema(summary="Editar parte da exceção"),
    destroy=extend_schema(summary="Apagar exceção"),
)
class AvailabilityExceptionViewSet(AgendaViewSet):
    model = AvailabilityException
    serializer_class = AvailabilityExceptionSerializer

    def get_queryset(self) -> QuerySet[Any]:
        queryset = super().get_queryset()
        if self.action != "list":
            return queryset
        inicio, fim = _data(self.request, "from"), _data(self.request, "to")
        if inicio is not None:
            queryset = queryset.filter(date__gte=inicio)
        if fim is not None:
            queryset = queryset.filter(date__lte=fim)
        return queryset

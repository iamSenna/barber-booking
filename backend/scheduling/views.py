"""CRUD da disponibilidade (issue #13): o dono mexe na agenda de todos, o profissional só
na própria. Leitura pública dos horários é a API de horários livres (#15), não esta."""

from datetime import date
from typing import Any

from django.db.models import QuerySet
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import serializers, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Role
from accounts.permissions import has_role, is_owner
from catalog.models import Professional, Service
from tenants.views import tenant_or_404

from .models import Availability, AvailabilityException
from .selectors import PASSO_PADRAO, horarios_livres
from .serializers import AvailabilityExceptionSerializer, AvailabilitySerializer, SlotsSerializer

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


SERVICE_PARAM = OpenApiParameter("service", int, required=True, description="Id do serviço.")
DAY_PARAM = OpenApiParameter("day", date, required=True, description="Dia, AAAA-MM-DD.")


@extend_schema(
    summary="Horários livres de um dia (público)",
    description=(
        "Horários em que o serviço cabe: dentro da disponibilidade, sem cruzar reserva ativa, "
        "respeitando a antecedência mínima e o horizonte da barbearia. Sem `professional`, "
        "todos os que atendem o serviço. No passado ou fora do horizonte, lista vazia."
    ),
    parameters=[SERVICE_PARAM, DAY_PARAM, PROFESSIONAL_PARAM],
    responses=SlotsSerializer,
    auth=[],
)
class SlotsView(APIView):
    """`GET /slots?service=&professional=&day=` (issue #15): o que o cliente escolhe."""

    permission_classes = [AllowAny]

    def get(self, request: Request) -> Response:
        tenant = tenant_or_404()
        service = self._service(request)
        day = _data(request, "day")
        if day is None:
            raise serializers.ValidationError({"day": "Informe o dia, AAAA-MM-DD."})
        fuso = tenant.tzinfo
        slots = sorted(
            (slot.inicio, slot.fim, professional.pk)
            for professional in self._profissionais(request, service)
            for slot in horarios_livres(professional, service, day)
        )
        return Response(
            {
                "day": day.isoformat(),
                "timezone": tenant.timezone,
                "step_minutes": int(PASSO_PADRAO.total_seconds() // 60),
                "slots": [
                    {
                        "start": inicio.astimezone(fuso).isoformat(),
                        "end": fim.astimezone(fuso).isoformat(),
                        "professional": pk,
                    }
                    for inicio, fim, pk in slots
                ],
            }
        )

    def _service(self, request: Request) -> Service:
        valor = request.query_params.get("service", "")
        if not valor.isdigit():
            raise serializers.ValidationError({"service": "Informe o id do serviço."})
        service: Service | None = Service.objects.filter(pk=int(valor), is_active=True).first()
        if service is None:
            raise serializers.ValidationError({"service": "Serviço não encontrado."})
        return service

    def _profissionais(self, request: Request, service: Service) -> list[Professional]:
        # Serviço sem restrição: qualquer profissional ativo; restrito: só os apontados.
        elegiveis = Professional.objects.filter(is_active=True)
        if service.professionals.exists():
            elegiveis = elegiveis.filter(services=service)
        valor = request.query_params.get("professional")
        if valor:
            if not valor.isdigit():
                raise serializers.ValidationError({"professional": "Informe o id."})
            elegiveis = elegiveis.filter(pk=int(valor))
            if not elegiveis.exists():
                raise serializers.ValidationError(
                    {"professional": "Profissional não encontrado ou não atende este serviço."}
                )
        return list(elegiveis.select_related("tenant"))

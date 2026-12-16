"""Agenda pela API: disponibilidade (#13), horários livres (#15) e reserva (#16).

Disponibilidade: o dono mexe na agenda de todos, o profissional só na própria. Reserva:
criar exige o telefone verificado no piloto, cancelar e remarcar são do dono e do profissional pela
sessão, e do cliente pelo token assinado da própria reserva (ADR 0005). Nenhuma view grava
`Booking`: tudo passa por `scheduling.services`.
"""

from datetime import UTC, date, datetime
from typing import Any, NoReturn
from uuid import UUID

from django.db.models import QuerySet
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    extend_schema_view,
)
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, NotFound, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle
from rest_framework.views import APIView

from accounts.models import Role, User
from accounts.permissions import has_role, is_owner
from catalog.models import Professional, Service
from core.serializers import DetailSerializer
from core.throttling import ThrottlePorJanela
from messaging.access import required as verification_required
from messaging.pilot import permits
from messaging.service import LinkDeliverySerializer, enqueue_link, link_status
from tenants.views import tenant_or_404

from .exceptions import ReservaAlterada, ReservaRecusada
from .models import (
    Availability,
    AvailabilityException,
    Booking,
    BookingSource,
    BookingStatus,
)
from .selectors import PASSO_PADRAO, dias_com_atendimento, horarios_livres
from .serializers import (
    AvailabilityExceptionSerializer,
    AvailabilitySerializer,
    BookingCreateSerializer,
    BookingRepetidaSerializer,
    BookingRescheduleSerializer,
    BookingSerializer,
    BookingWithTokenSerializer,
    InicioComFusoField,
    PublicBookingSerializer,
    PublicBookingWithTokenSerializer,
    RecusaSerializer,
    SlotDaysSerializer,
    SlotsSerializer,
)
from .services import (
    ReservaFeita,
    cancelar_reserva,
    criar_reserva,
    executar_uma_vez,
    remarcar_reserva,
)
from .tokens import TokenInvalido, reserva_do_token, token_da_reserva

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


def _id_param(request: Request, nome: str) -> int | None:
    """Id numérico do query param: ausente ou vazio é `None`; "0" é um id (filtra e não acha).
    Só dígitos ASCII: `isdigit()` aceita "²", que `int()` recusa."""
    valor = request.query_params.get(nome)
    if valor is None or valor == "":
        return None
    if not (valor.isascii() and valor.isdigit()):
        raise serializers.ValidationError({nome: "Informe o id."})
    return int(valor)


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
        professional = _id_param(self.request, "professional")
        if professional is not None:
            queryset = queryset.filter(professional_id=professional)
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
        service = _service(request)
        day = _data(request, "day")
        if day is None:
            raise serializers.ValidationError({"day": "Informe o dia, AAAA-MM-DD."})
        fuso = tenant.tzinfo
        slots = sorted(
            (slot.inicio, slot.fim, professional.pk)
            for professional in _profissionais(request, service)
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


def _service(request: Request) -> Service:
    valor = request.query_params.get("service", "")
    if not (valor.isascii() and valor.isdigit()):
        raise serializers.ValidationError({"service": "Informe o id do serviço."})
    service: Service | None = Service.objects.filter(pk=int(valor), is_active=True).first()
    if service is None:
        raise serializers.ValidationError({"service": "Serviço não encontrado."})
    return service


def _profissionais(request: Request, service: Service) -> list[Professional]:
    # Serviço sem restrição: qualquer profissional ativo; restrito: só os apontados.
    elegiveis = Professional.objects.filter(is_active=True)
    if service.professionals.exists():
        elegiveis = elegiveis.filter(services=service)
    professional = _id_param(request, "professional")
    if professional is not None:
        elegiveis = elegiveis.filter(pk=professional)
        if not elegiveis.exists():
            raise serializers.ValidationError(
                {"professional": "Profissional não encontrado ou não atende este serviço."}
            )
    return list(elegiveis.select_related("tenant"))


@extend_schema(
    summary="Dias com atendimento (público)",
    description=(
        "Os dias, de hoje (no fuso da barbearia) até o fim do horizonte, em que algum dos "
        "profissionais que atendem o serviço tem janela na agenda (semana padrão e exceções, "
        'dia fechado fora). Diz "há atendimento nesse dia", não "há vaga": reservas, '
        "antecedência mínima e o fim do dia de hoje não entram; use `GET /slots` para os "
        "horários livres. Sem `professional`, todos os que atendem o serviço."
    ),
    parameters=[SERVICE_PARAM, PROFESSIONAL_PARAM],
    responses=SlotDaysSerializer,
    auth=[],
)
class SlotDaysView(APIView):
    """`GET /slots/days?service=&professional=` (issue #40): quais dias o seletor habilita.

    Só olha a agenda (`dias_com_atendimento`), nunca `horarios_livres`: é "há atendimento",
    não "há vaga".
    """

    permission_classes = [AllowAny]

    def get(self, request: Request) -> Response:
        tenant = tenant_or_404()
        service = _service(request)
        profissionais = _profissionais(request, service)
        hoje = datetime.now(tenant.tzinfo).date()
        dias = dias_com_atendimento(profissionais, hoje, tenant.booking_horizon_days + 1)
        return Response(
            {
                "timezone": tenant.timezone,
                "horizon_days": tenant.booking_horizon_days,
                "days": [dia.isoformat() for dia in dias],
            }
        )


# --- reserva (#16) ---------------------------------------------------------------------------


class ReservaRecusadaAPI(APIException):
    """`ReservaRecusada` do service na API: 409 com `detail` e o `code` estável da exceção.

    400 fica para o que está mal formado no pedido (telefone, ids); 409 é a agenda ou a reserva
    recusando um pedido bem formado (horário tomado, fora da agenda, prazo vencido...).
    """

    status_code = status.HTTP_409_CONFLICT

    def __init__(self, erro: ReservaRecusada) -> None:
        super().__init__({"detail": str(erro), "code": erro.code})


def _recusar(erro: ReservaRecusada) -> NoReturn:
    raise ReservaRecusadaAPI(erro) from erro


def _equipe(request: Request) -> bool:
    return has_role(request.user, Role.OWNER, Role.PROFESSIONAL)


class _ThrottleDeReserva(ThrottlePorJanela):
    """Limites da criação pública de reserva (ADR 0005, item 5). Dono e profissional logados
    (painel) ficam fora: o limite é para quem não provou nada ainda."""

    def isento(self, request: Request, view: APIView) -> bool:
        return _equipe(request)


class BookingIpThrottle(_ThrottleDeReserva):
    scope = "bookings.ip"

    def get_cache_key(self, request: Request, view: APIView) -> str:
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class BookingPhoneThrottle(_ThrottleDeReserva):
    """Por telefone dentro da barbearia: muitos IPs não fazem muitas reservas no mesmo nome."""

    scope = "bookings.phone"

    def get_cache_key(self, request: Request, view: APIView) -> str | None:
        phone = request.data.get("phone") if isinstance(request.data, dict) else None
        if not isinstance(phone, str) or not phone.strip():
            return None  # o serializer responde 400
        tenant = tenant_or_404()
        return self.cache_format % {"scope": self.scope, "ident": f"{tenant.pk}:{phone.strip()}"}


MAL_FORMADO = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description="Pedido mal formado: um objeto com as mensagens por campo (`{campo: [...]}`).",
)
LIMITE = OpenApiResponse(
    response=DetailSerializer,
    description=(
        "Limite de pedidos atingido; o header `Retry-After` diz em quantos segundos tentar de novo."
    ),
)
# Pela sessão: 404 é "não existe para você" (reserva de outra agenda, host da plataforma), sem
# `code` garantido; 409 é sempre a agenda recusando, com `code`.
RESPOSTAS_DE_RECUSA = {403: DetailSerializer, 404: DetailSerializer, 409: RecusaSerializer}
# Pelo token: o 404 também tem `code` (`token_invalido`, `platform_host`).
RESPOSTAS_PELO_TOKEN = {404: RecusaSerializer, 409: RecusaSerializer}
TOKEN_PARAM = OpenApiParameter(
    "token", str, OpenApiParameter.PATH, description='Token do link "meu horário" da reserva.'
)


KEY_PARAM = OpenApiParameter(
    "Idempotency-Key",
    OpenApiTypes.UUID,
    OpenApiParameter.HEADER,
    description="UUID da intenção. Reenvie a mesma chave ao repetir o mesmo pedido.",
)
EXPECTED_PARAM = OpenApiParameter(
    "Booking-Id",
    int,
    OpenApiParameter.HEADER,
    description="ID confirmado. Recusa a mudança se o link já aponta para outra reserva.",
)


def _chave(request: Request) -> UUID | None:
    valor = request.headers.get("Idempotency-Key")
    if valor is None:
        return None
    try:
        return UUID(valor)
    except ValueError as erro:
        raise serializers.ValidationError({"Idempotency-Key": "Informe um UUID."}) from erro


def _esperada(request: Request) -> int | None:
    valor = request.headers.get("Booking-Id")
    if valor is None:
        return None
    if not (valor.isascii() and valor.isdigit() and len(valor) <= 19 and int(valor) > 0):
        raise serializers.ValidationError({"Booking-Id": "Informe o id da reserva."})
    return int(valor)


class BookingPagination(PageNumberPagination):
    """Só a lista de reservas pagina (o projeto não tem paginação global): 50 por página."""

    page_size = 50


def _instante(request: Request, nome: str) -> datetime:
    """Filtro `from`/`to` da lista: obrigatório, ISO 8601 com fuso, como o `start` do POST."""
    valor = request.query_params.get(nome)
    if not valor:
        raise serializers.ValidationError({nome: "Obrigatório: instante ISO 8601 com fuso."})
    try:
        instante: datetime = InicioComFusoField().run_validation(valor)
    except serializers.ValidationError as erro:
        raise serializers.ValidationError({nome: erro.detail}) from None
    return instante


STATUS_PARAM = OpenApiParameter(
    "status", str, enum=BookingStatus.values, description="Só reservas nesta situação."
)
FROM_INSTANT_PARAM = OpenApiParameter(
    "from",
    datetime,
    required=True,
    description="Reservas que começam a partir deste instante (inclusive), ISO 8601 com fuso.",
)
TO_INSTANT_PARAM = OpenApiParameter(
    "to",
    datetime,
    required=True,
    description="Reservas que começam antes deste instante (exclusive), ISO 8601 com fuso.",
)


@extend_schema_view(
    list=extend_schema(
        summary="Listar reservas (dono: todas; profissional: da própria agenda)",
        description=(
            "Só pela sessão de equipe; o token do cliente não vale aqui. Ordenada pelo início. "
            "`from` (inclusive) e `to` (exclusive) são obrigatórios, ISO 8601 com fuso (sem um "
            "deles ou sem fuso: 400). Paginada (50 por página). Sem `token`: ele só vem no "
            "detalhe."
        ),
        parameters=[FROM_INSTANT_PARAM, TO_INSTANT_PARAM, PROFESSIONAL_PARAM, STATUS_PARAM],
        responses={200: BookingSerializer, 400: MAL_FORMADO, 403: DetailSerializer},
    ),
    retrieve=extend_schema(
        summary="Uma reserva com o token do link (dono: qualquer; profissional: da própria agenda)",
        description=(
            'O `token` é o mesmo do link "meu horário" que o POST devolveu, para a equipe '
            "reenviar o link ao cliente; se a reserva foi remarcada, ele abre a vigente "
            "(`rescheduled_to`). 404 fora da agenda do profissional."
        ),
        responses={200: BookingWithTokenSerializer, 403: DetailSerializer, 404: DetailSerializer},
    ),
    create=extend_schema(
        summary="Reservar pelo site ou pelo painel",
        description=(
            "Com `customer_verification`, o site exige sessão verificada do telefone da reserva. "
            "O dono reserva em qualquer agenda da barbearia. Profissionais só podem reservar "
            "na própria agenda ativa (403 sem vínculo ou em outra agenda). "
            "201 com o `token` do link, sem perfil. "
            "O mesmo pedido repetido "
            "(telefone, profissional, serviço e horário iguais, reserva ainda ativa) responde "
            "200 só com `id`, horário e `token` nulo, sem os dados do cliente. Limites por IP "
            "e por telefone (429). Exige o cookie `csrftoken` e o header `X-CSRFToken` mesmo "
            "sem sessão (403 sem eles)."
        ),
        parameters=[KEY_PARAM],
        request=BookingCreateSerializer,
        responses={
            201: PublicBookingWithTokenSerializer,
            200: BookingRepetidaSerializer,
            400: MAL_FORMADO,
            403: DetailSerializer,
            404: RecusaSerializer,
            409: RecusaSerializer,
            429: LIMITE,
        },
        auth=[],
    ),
    cancel=extend_schema(
        summary="Cancelar (dono: qualquer; profissional: da própria agenda)",
        request=None,
        responses={200: BookingSerializer, **RESPOSTAS_DE_RECUSA},
    ),
    reschedule=extend_schema(
        summary="Remarcar (dono: qualquer; profissional: da própria agenda)",
        description="Cria uma sucessora se o horário mudar. Para o mesmo início, mantém a atual.",
        request=BookingRescheduleSerializer,
        responses={201: BookingWithTokenSerializer, 400: MAL_FORMADO, **RESPOSTAS_DE_RECUSA},
    ),
    by_token=extend_schema(
        summary="Minha reserva (pelo token)",
        description=(
            "A reserva vigente do link: se ela foi remarcada, devolve a que a substituiu "
            "(`rescheduled_to`), então o link antigo continua abrindo o horário atual. Vale "
            "até o fim desse horário; depois, 404 `token_invalido`."
        ),
        parameters=[TOKEN_PARAM],
        responses={200: PublicBookingSerializer, 404: RecusaSerializer},
        auth=[],
    ),
    cancel_by_token=extend_schema(
        summary="Cancelar minha reserva (pelo token)",
        description="Até `booking_cancel_min_hours` antes do início; depois, 409 `prazo_vencido`.",
        parameters=[TOKEN_PARAM, KEY_PARAM, EXPECTED_PARAM],
        request=None,
        responses={200: PublicBookingSerializer, 400: MAL_FORMADO, **RESPOSTAS_PELO_TOKEN},
        auth=[],
    ),
    reschedule_by_token=extend_schema(
        summary="Remarcar minha reserva (pelo token)",
        description=(
            "Mesmo prazo do cancelamento. Se o início mudar, devolve nova reserva e token. "
            "O link antigo segue a remarcação. Para o mesmo início, mantém a reserva atual."
        ),
        parameters=[TOKEN_PARAM, KEY_PARAM, EXPECTED_PARAM],
        request=BookingRescheduleSerializer,
        responses={201: PublicBookingWithTokenSerializer, 400: MAL_FORMADO, **RESPOSTAS_PELO_TOKEN},
        auth=[],
    ),
)
class BookingViewSet(viewsets.GenericViewSet[Booking]):
    """`/bookings` (issue #16, parte B). Três maneiras de chegar numa reserva:

    - `POST /bookings`: cliente pelo site, dono em todas as agendas ou profissional na própria.
    - `POST /bookings/{id}/cancel|reschedule`: sessão de dono (qualquer reserva) ou de
      profissional (só as da própria agenda; as outras não existem para ele: 404). Sem prazo.
    - `GET|POST /bookings/r/{token}[/cancel|/reschedule]`: o cliente, com o token da própria
      reserva (ADR 0005), respeitando o prazo da barbearia. O token segue `rescheduled_to`
      até a reserva vigente (remarcar não invalida o link antigo). Token inválido, vencido
      (horário já terminou), de outra barbearia ou de reserva inexistente: 404 `token_invalido`.
    """

    lookup_value_regex = r"\d+"
    serializer_class = BookingSerializer
    pagination_class = BookingPagination
    TOKEN = r"r/(?P<token>[^/]+)"  # noqa: S105 (é o padrão da URL, não um segredo)

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        tenant_or_404()
        super().initial(request, *args, **kwargs)

    def get_permissions(self) -> list[Any]:
        if self.action in ("list", "retrieve", "cancel", "reschedule", "send_link"):
            return [OwnerOrProfessional()]
        return [AllowAny()]

    def get_throttles(self) -> list[BaseThrottle]:
        if self.action == "create":
            return [BookingIpThrottle(), BookingPhoneThrottle()]
        return []

    def get_queryset(self) -> QuerySet[Booking]:
        if getattr(self, "swagger_fake_view", False):
            vazio: QuerySet[Booking] = Booking.all_tenants.none()
            return vazio
        queryset: QuerySet[Booking] = Booking.objects.select_related(
            "professional", "service", "customer", "tenant"
        )
        if not is_owner(self.request.user):
            # Profissional: só as reservas da própria agenda; as outras não existem para ele.
            queryset = queryset.filter(professional__user_id=self.request.user.pk or 0)
        return queryset

    @extend_schema(
        methods=["GET"], responses=LinkDeliverySerializer, operation_id="booking_link_status"
    )
    @extend_schema(
        methods=["POST"],
        request=None,
        responses={202: LinkDeliverySerializer},
        operation_id="booking_link_send",
        parameters=[
            OpenApiParameter(
                "Idempotency-Key", OpenApiTypes.UUID, OpenApiParameter.HEADER, required=True
            )
        ],
    )
    @action(detail=True, methods=["get", "post"], url_path="send-link")
    def send_link(self, request: Request, pk: str | None = None) -> Response:
        booking = self.get_object()
        if request.method == "GET":
            return link_status(booking)
        if request.data:
            raise serializers.ValidationError("Envie o pedido sem corpo.")
        return enqueue_link(booking, request.user.pk or 0, _chave(request))

    # O DRF só exige CSRF quando há sessão; a criação é anônima, então sem isto um formulário
    # em outro site faria o navegador de qualquer visitante reservar aqui (e com o IP dele).
    # Mesma régua do login (`accounts.views.LoginView`); a SPA já manda o header.
    @method_decorator(csrf_protect)
    def create(self, request: Request) -> Response:
        dados = BookingCreateSerializer(data=request.data)
        dados.is_valid(raise_exception=True)
        pedido = dados.validated_data
        equipe = _equipe(request)
        verified = False
        if not equipe:
            verified = (
                isinstance(request.user, User)
                and has_role(request.user, Role.CLIENT)
                and request.session.get("verified_customer") == request.user.customer_session_id
                and request.user.phone == pedido["phone"]
            )
            if not permits(pedido["phone"]) or (verification_required() and not verified):
                raise PermissionDenied("Verifique o WhatsApp deste agendamento.")
        inicio = pedido["start"]
        dados_chave = (
            "criar",
            request.user.pk,
            pedido["professional"].pk,
            pedido["service"].pk,
            inicio.astimezone(UTC).isoformat(),
            pedido["phone"],
            pedido["name"],
        )

        def autorizar_agenda() -> None:
            # Identidade antes da agenda, na mesma ordem do agente. Revalidar também
            # no replay, pois telefone, papel ou vínculo podem mudar após a autenticação.
            user = request.user
            if (
                not isinstance(user, User)
                or not User.objects.select_for_update(no_key=True)
                .filter(
                    pk=user.pk,
                    tenant=tenant_or_404(),
                    phone=user.phone,
                    auth_revision=user.auth_revision,
                    role=user.role,
                    is_active=True,
                )
                .exists()
            ):
                raise PermissionDenied("Sua conta mudou. Entre novamente.")
            if not equipe:
                if not permits(pedido["phone"]):
                    raise PermissionDenied("Verifique o WhatsApp deste agendamento.")
                return
            if is_owner(user):
                return
            if (
                not Professional.objects.select_for_update()
                .filter(pk=pedido["professional"].pk, user_id=request.user.pk, is_active=True)
                .exists()
            ):
                raise PermissionDenied("Você só pode reservar na sua própria agenda ativa.")

        def criar() -> ReservaFeita:
            return criar_reserva(
                professional=pedido["professional"],
                service=pedido["service"],
                inicio=pedido["start"],
                phone=pedido["phone"],
                name=pedido["name"],
                source=BookingSource.PANEL if equipe else BookingSource.LINK,
            )

        try:
            feita = executar_uma_vez(
                _chave(request),
                dados_chave,
                criar,
                autorizar=autorizar_agenda if equipe or verified else None,
            )
        except ReservaRecusada as erro:
            _recusar(erro)
        if feita.repetida:
            # Sem `customer` nem token: repetir o pedido não prova ser o cliente (decisão de 05/12).
            corpo = BookingRepetidaSerializer(self._reler(feita.reserva)).data
            return Response(corpo, status=status.HTTP_200_OK)
        return self._com_token(feita.reserva, token_da_reserva(feita.reserva))

    def list(self, request: Request) -> Response:
        queryset = self.get_queryset().order_by("slot", "pk")
        inicio, fim = _instante(request, "from"), _instante(request, "to")
        queryset = queryset.filter(slot__startswith__gte=inicio, slot__startswith__lt=fim)
        professional = _id_param(request, "professional")
        if professional is not None:
            queryset = queryset.filter(professional_id=professional)
        situacao = request.query_params.get("status")
        if situacao:
            if situacao not in BookingStatus.values:
                raise serializers.ValidationError({"status": "Situação desconhecida."})
            queryset = queryset.filter(status=situacao)
        pagina = self.paginate_queryset(queryset)
        corpo = BookingSerializer(pagina, many=True).data  # type: ignore[arg-type]
        return self.get_paginated_response(corpo)

    def retrieve(self, request: Request, pk: str) -> Response:
        reserva = self.get_object()
        token = token_da_reserva(reserva)
        return Response(BookingWithTokenSerializer(reserva, context={"token": token}).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, pk: str) -> Response:
        cancelada = self._cancelar(self.get_object(), forcar=True)
        return Response(BookingSerializer(self._reler(cancelada)).data)

    @action(detail=True, methods=["post"])
    def reschedule(self, request: Request, pk: str) -> Response:
        nova = self._remarcar(request, self.get_object(), forcar=True)
        return self._com_token(nova, token_da_reserva(nova), equipe=True)

    @action(detail=False, methods=["get"], url_path=TOKEN, url_name="by-token")
    def by_token(self, request: Request, token: str) -> Response:
        return self._reserva(self._pelo_token(token))

    @action(detail=False, methods=["post"], url_path=TOKEN + "/cancel", url_name="cancel-by-token")
    def cancel_by_token(self, request: Request, token: str) -> Response:
        return self._reserva(self._alterar_por_token(request, token, cancelar=True))

    @action(
        detail=False,
        methods=["post"],
        url_path=TOKEN + "/reschedule",
        url_name="reschedule-by-token",
    )
    def reschedule_by_token(self, request: Request, token: str) -> Response:
        nova = self._alterar_por_token(request, token, cancelar=False)
        return self._com_token(nova, token_da_reserva(nova))

    # --- apoio -------------------------------------------------------------------------------

    def _alterar_por_token(self, request: Request, token: str, *, cancelar: bool) -> Booking:
        # A assinatura e a validade são exigidas inclusive no replay de uma operação.
        reserva = self._pelo_token(token)
        esperada = _esperada(request)
        inicio: datetime | None = None
        if not cancelar:
            dados = BookingRescheduleSerializer(data=request.data)
            dados.is_valid(raise_exception=True)
            inicio = dados.validated_data["start"].astimezone(UTC)
        pedido = (
            "cancelar" if cancelar else "remarcar",
            token,
            esperada,
            inicio.isoformat() if inicio else None,
        )

        def alterar() -> ReservaFeita:
            if esperada is not None and esperada != reserva.pk:
                raise ReservaAlterada()
            resultado = (
                cancelar_reserva(reserva) if inicio is None else remarcar_reserva(reserva, inicio)
            )
            return ReservaFeita(resultado, repetida=False)

        try:
            return executar_uma_vez(_chave(request), pedido, alterar, cancelamento=cancelar).reserva
        except ReservaRecusada as erro:
            _recusar(erro)

    def _pelo_token(self, token: str) -> Booking:
        try:
            return reserva_do_token(token)
        except TokenInvalido as erro:
            raise NotFound({"detail": str(erro), "code": erro.code}) from erro

    def _cancelar(self, reserva: Booking, *, forcar: bool) -> Booking:
        try:
            return cancelar_reserva(reserva, forcar=forcar)
        except ReservaRecusada as erro:
            _recusar(erro)

    def _remarcar(self, request: Request, reserva: Booking, *, forcar: bool) -> Booking:
        dados = BookingRescheduleSerializer(data=request.data)
        dados.is_valid(raise_exception=True)
        try:
            return remarcar_reserva(reserva, dados.validated_data["start"], forcar=forcar)
        except ReservaRecusada as erro:
            _recusar(erro)

    def _reler(self, reserva: Booking) -> Booking:
        """Relida com os vínculos que o serializer mostra (o service devolve sem `tenant`)."""
        relida: Booking = Booking.objects.select_related(
            "professional", "service", "customer", "tenant"
        ).get(pk=reserva.pk)
        return relida

    def _reserva(self, reserva: Booking) -> Response:
        return Response(PublicBookingSerializer(self._reler(reserva)).data)

    def _com_token(self, reserva: Booking, token: str, *, equipe: bool = False) -> Response:
        """Formato de criar e remarcar: a reserva mais o `token`."""
        serializer = BookingWithTokenSerializer if equipe else PublicBookingWithTokenSerializer
        corpo = serializer(self._reler(reserva), context={"token": token}).data
        return Response(corpo, status=status.HTTP_201_CREATED)

"""Área privada do titular do WhatsApp. A identidade vem da sessão verificada."""

from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from django.conf import settings
from django.contrib.auth import login
from django.core.exceptions import ValidationError as ModelValidationError
from django.db import IntegrityError
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.generics import ListAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle
from rest_framework.views import APIView

from accounts.models import Role, User, validate_e164
from accounts.permissions import has_role
from accounts.serializers import UserSerializer
from scheduling.exceptions import ReservaRecusada
from scheduling.models import ACTIVE_STATUSES, Booking
from scheduling.serializers import BookingRescheduleSerializer, PublicBookingSerializer
from scheduling.services import ReservaFeita, cancelar_reserva, executar_uma_vez, remarcar_reserva
from tenants.views import tenant_or_404

from . import access, reminders
from .pilot import permits
from .service import LinkDeliverySerializer, enqueue_link


class CodeRequest(serializers.Serializer[None]):
    phone = serializers.CharField(max_length=16, validators=[validate_e164])
    purpose = serializers.ChoiceField(choices=["customer_login", "first_booking"])


class CodeReceipt(serializers.Serializer[None]):
    challenge = serializers.UUIDField()


class CodeVerification(CodeRequest):
    challenge = serializers.UUIDField()
    code = serializers.RegexField(r"^[0-9]{6}$", max_length=6, write_only=True)
    name = serializers.CharField(max_length=120, required=False, allow_blank=True)


@method_decorator(never_cache, name="dispatch")
@method_decorator(csrf_protect, name="post")
class RequestCode(APIView):
    permission_classes = [AllowAny]

    @extend_schema(request=CodeRequest, responses={202: CodeReceipt})
    def post(self, request: Request) -> Response:
        tenant_or_404()
        if request.user.is_authenticated:
            raise PermissionDenied("Saia da conta antes de trocar o telefone.")
        data = CodeRequest(data=request.data)
        data.is_valid(raise_exception=True)
        result = access.issue(ip=BaseThrottle().get_ident(request) or "", **data.validated_data)
        if not result:
            return Response({"detail": "O envio de códigos está indisponível."}, status=503)
        return Response({"challenge": result}, status=202)


@method_decorator(never_cache, name="dispatch")
@method_decorator(csrf_protect, name="post")
@method_decorator(sensitive_post_parameters("code"), name="dispatch")
class VerifyCode(APIView):
    permission_classes = [AllowAny]

    @extend_schema(request=CodeVerification, responses=UserSerializer)
    @sensitive_variables()
    def post(self, request: Request) -> Response:
        tenant_or_404()
        if request.user.is_authenticated:
            raise PermissionDenied()
        data = CodeVerification(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        try:
            user = access.consume(digits=values.pop("code"), **values)
        except (IntegrityError, ModelValidationError):
            user = None
        if not user:
            return Response({"detail": "Código inválido ou vencido."}, status=400)
        login(request, user)
        request.session["verified_customer"] = user.customer_session_id
        request.session.set_expiry(12 * 3600)
        return Response(UserSerializer(user).data)


class VerifiedCustomer(BasePermission):
    def has_permission(self, request: Request, view: APIView) -> bool:
        return (
            isinstance(request.user, User)
            and has_role(request.user, Role.CLIENT)
            and permits(request.user.phone)
            and request.session.get("verified_customer") == request.user.customer_session_id
        )


class CustomerBookingSerializer(PublicBookingSerializer):
    service_label = serializers.CharField()
    professional_label = serializers.CharField()
    rescheduled = serializers.BooleanField()


class CustomerPage(PageNumberPagination):
    page_size = 10


@method_decorator(never_cache, name="dispatch")
class MyBookings(ListAPIView[Booking]):
    permission_classes = [VerifiedCustomer]
    serializer_class = CustomerBookingSerializer
    pagination_class = CustomerPage
    queryset = Booking.all_tenants.none()

    @extend_schema(parameters=[OpenApiParameter("group", str, enum=["upcoming", "history"])])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        group = request.query_params.get("group", "upcoming")
        if group not in ("upcoming", "history"):
            raise serializers.ValidationError({"group": "Escolha upcoming ou history."})
        own = Booking.objects.filter(customer_id=request.user.pk)
        rows = (
            own.filter(rescheduled_to=None)
            .select_related("tenant")
            .annotate(rescheduled=Exists(own.filter(rescheduled_to_id=OuterRef("pk"))))
        )
        active = Q(status__in=ACTIVE_STATUSES, slot__endswith__gt=timezone.now())
        if group == "upcoming":
            rows = rows.filter(active).order_by("slot", "id")
        else:
            rows = rows.exclude(active).order_by("-slot", "-id")
        page = self.paginate_queryset(rows)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class Choice(serializers.Serializer[None]):
    enabled = serializers.BooleanField()


class Preferences(Choice):
    available = serializers.BooleanField()


@method_decorator(never_cache, name="dispatch")
class ReminderPreference(APIView):
    permission_classes = [VerifiedCustomer]

    @extend_schema(responses=Preferences)
    def get(self, request: Request) -> Response:
        last = reminders.preference(cast(User, request.user))
        return Response(
            {"enabled": bool(last and last.enabled), "available": bool(settings.REMINDER_HOURS)}
        )

    @extend_schema(request=Choice, responses=Preferences)
    def post(self, request: Request) -> Response:
        choice = Choice(data=request.data)
        choice.is_valid(raise_exception=True)
        value = choice.validated_data["enabled"]
        if value and not settings.REMINDER_HOURS:
            return Response({"detail": "Lembretes desativados."}, status=409)
        try:
            reminders.choose(cast(User, request.user), value)
        except ValueError as exc:
            raise PermissionDenied() from exc
        return self.get(request)


KEY = OpenApiParameter("Idempotency-Key", OpenApiTypes.UUID, OpenApiParameter.HEADER, required=True)


def intent(request: Request) -> UUID:
    try:
        return UUID(request.headers.get("Idempotency-Key", ""))
    except ValueError as exc:
        raise serializers.ValidationError({"Idempotency-Key": "Informe um UUID."}) from exc


def own_booking(request: Request, pk: int) -> Booking:
    booking: Booking = get_object_or_404(Booking.objects.filter(customer_id=request.user.pk), pk=pk)
    return booking


class MyLink(APIView):
    permission_classes = [VerifiedCustomer]

    @extend_schema(request=None, parameters=[KEY], responses={202: LinkDeliverySerializer})
    def post(self, request: Request, pk: int) -> Response:
        if request.data:
            raise serializers.ValidationError("Envie o pedido sem corpo.")
        return enqueue_link(
            own_booking(request, pk),
            cast(User, request.user).pk,
            intent(request),
            self_service=True,
        )


def change(request: Request, pk: int, start: datetime | None) -> Response:
    booking = own_booking(request, pk)

    def execute() -> ReservaFeita:
        result = (
            cancelar_reserva(booking, forcar=False)
            if start is None
            else remarcar_reserva(booking, start, forcar=False)
        )
        return ReservaFeita(result, False)

    operation = (
        "customer",
        request.user.pk,
        pk,
        start.astimezone(UTC).isoformat() if start else "cancel",
    )
    try:
        result = executar_uma_vez(intent(request), operation, execute, cancelamento=start is None)
    except ReservaRecusada as exc:
        return Response({"code": exc.code, "detail": str(exc)}, status=409)
    return Response(PublicBookingSerializer(result.reserva).data)


class CancelMine(APIView):
    permission_classes = [VerifiedCustomer]

    @extend_schema(request=None, parameters=[KEY], responses=PublicBookingSerializer)
    def post(self, request: Request, pk: int) -> Response:
        return change(request, pk, None)


class MoveMine(APIView):
    permission_classes = [VerifiedCustomer]

    @extend_schema(
        request=BookingRescheduleSerializer, parameters=[KEY], responses=PublicBookingSerializer
    )
    def post(self, request: Request, pk: int) -> Response:
        data = BookingRescheduleSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        return change(request, pk, data.validated_data["start"])

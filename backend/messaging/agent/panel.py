from django.db import transaction
from django.db.models import Prefetch, QuerySet
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from messaging.channels import active
from messaging.models import Channel, Conversation, Turn
from scheduling.views import OwnerOrProfessional

from .engine import change
from .model import sensitive


class Entry(serializers.Serializer[Turn]):
    created_at = serializers.DateTimeField()
    message = serializers.SerializerMethodField()
    answer = serializers.CharField()
    delivery = serializers.SerializerMethodField()

    def get_message(self, t: Turn) -> str:
        if not t.event:
            return "Atendimento assumido" if t.tool == "take" else "Automação retomada"
        return "Conteúdo protegido" if sensitive(t.event.text) else t.event.text[:500]

    def get_delivery(self, t: Turn) -> str:
        return t.dispatch.state if hasattr(t, "dispatch") else ""


class Thread(serializers.Serializer[Conversation]):
    id = serializers.IntegerField()
    sender = serializers.CharField()
    paused = serializers.CharField()
    assigned_to = serializers.IntegerField(allow_null=True)
    revision = serializers.IntegerField()
    recent = Entry(many=True)


class Control(serializers.Serializer[None]):
    action = serializers.ChoiceField(choices=["take", "resume"])
    revision = serializers.IntegerField(min_value=1)


class Pages(PageNumberPagination):
    page_size = 15


@method_decorator(never_cache, name="dispatch")
class Conversations(ListAPIView[Conversation]):
    serializer_class = Thread
    permission_classes = [OwnerOrProfessional]
    pagination_class = Pages

    def get_queryset(self) -> QuerySet[Conversation]:
        history = Turn.objects.select_related("event", "dispatch").order_by("-pk")[:4]
        rows: QuerySet[Conversation] = Conversation.objects.filter(channel__revoked_at=None)
        return rows.prefetch_related(
            Prefetch("turn_set", queryset=history, to_attr="recent")
        ).order_by("-updated_at", "-pk")


class Handle(APIView):
    permission_classes = [OwnerOrProfessional]

    @extend_schema(request=Control, responses={204: None})
    @transaction.atomic
    def post(self, request: Request, pk: int) -> Response:
        data = Control(data=request.data)
        data.is_valid(raise_exception=True)
        channel = get_object_or_404(
            Channel.objects.select_for_update(), conversation__pk=pk, revoked_at=None
        )
        chat = get_object_or_404(Conversation.objects.select_for_update(), pk=pk, channel=channel)
        resume = data.validated_data["action"] == "resume"
        if (
            not active(channel)
            or chat.revision != data.validated_data["revision"]
            or (resume and not chat.paused)
        ):
            return Response({"detail": "Conversa alterada. Atualize a lista."}, status=409)
        change(chat, "" if resume else "staff", request.user.pk)
        return Response(status=204)

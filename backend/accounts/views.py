"""Rotas de auth da v0.1 (ADR 0003, itens 5 e 6): csrf, login, logout e me."""

from typing import cast

from django.contrib.auth import authenticate, login, logout
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from core.throttling import ThrottlePorJanela

from .models import User
from .serializers import DetailSerializer, LoginSerializer, UserSerializer

INVALID_CREDENTIALS = "Telefone ou senha inválidos."


class CsrfView(APIView):
    """Garante o cookie `csrftoken`; a SPA chama antes do primeiro POST."""

    permission_classes = [AllowAny]

    @extend_schema(summary="Cookie CSRF", responses={200: DetailSerializer}, auth=[])
    @method_decorator(ensure_csrf_cookie)
    def get(self, request: Request) -> Response:
        return Response({"detail": "ok"})


class LoginThrottle(ThrottlePorJanela):
    """Limite por IP nas tentativas de login (cada tentativa custa um hash argon2)."""

    scope = "auth.login"

    def get_cache_key(self, request: Request, view: APIView) -> str:
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class LoginView(APIView):
    """Login por telefone e senha dentro da barbearia do host."""

    permission_classes = [AllowAny]
    throttle_classes = [LoginThrottle]

    @extend_schema(
        summary="Login",
        request=LoginSerializer,
        responses={
            200: UserSerializer,
            400: DetailSerializer,
            403: DetailSerializer,  # sem o cookie/header CSRF
            429: DetailSerializer,
        },
        auth=[],
    )
    # O DRF só exige CSRF quando já há sessão; aqui exigimos sempre (login CSRF).
    @method_decorator(csrf_protect)
    def post(self, request: Request) -> Response:
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = authenticate(
            request,
            phone=serializer.validated_data["phone"],
            password=serializer.validated_data["password"],
        )
        if user is None:
            return Response({"detail": INVALID_CREDENTIALS}, status=status.HTTP_400_BAD_REQUEST)
        login(request, user)
        return Response(UserSerializer(user).data)


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(summary="Logout", request=None, responses={204: None, 403: DetailSerializer})
    def post(self, request: Request) -> Response:
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    # 403 é a resposta normal sem sessão (ou com sessão de outro host, já encerrada).
    @extend_schema(
        summary="Conta da sessão atual",
        responses={200: UserSerializer, 403: DetailSerializer},
    )
    def get(self, request: Request) -> Response:
        user = cast(User, request.user)  # IsAuthenticated já garantiu
        return Response(UserSerializer(user).data)

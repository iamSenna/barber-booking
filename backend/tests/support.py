"""Apoio aos testes de API: cliente HTTP por host com login real (CSRF + sessão)."""

from typing import Any

from django.test import Client

from accounts.models import Role, User

CSRF = "/api/v1/auth/csrf"
LOGIN = "/api/v1/auth/login"
RYU = "ryu.localhost"
KEN = "ken.localhost"
SENHA = "corte-e-barba-2026"


class Api:
    """Cliente HTTP de um host, com login real (CSRF + sessão) e o token renovado por chamada.

    Cliente de barbearia não tem senha (ADR 0005), então para ele a sessão é forjada
    (`force_login`): é a sessão de cliente que a v0.3 vai abrir pelo WhatsApp.
    """

    def __init__(self, host: str, user: User | None = None) -> None:
        self.client = Client()
        self.host = host
        if user is not None and user.tenant_id is not None and user.role == Role.CLIENT:
            self.client.force_login(user)
            self.client.get(CSRF, HTTP_HOST=host)
        elif user is not None:
            self.client.get(CSRF, HTTP_HOST=host)
            resposta = self.client.post(
                LOGIN,
                {"phone": user.phone, "password": SENHA},
                content_type="application/json",
                HTTP_HOST=host,
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            assert resposta.status_code == 200, resposta.content

    def get(self, url: str) -> Any:
        return self.client.get(url, HTTP_HOST=self.host)

    def send(self, method: str, url: str, data: Any = None) -> Any:
        if "csrftoken" not in self.client.cookies:
            self.client.get(CSRF, HTTP_HOST=self.host)
        return getattr(self.client, method)(
            url,
            data,
            content_type="application/json",
            HTTP_HOST=self.host,
            HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
        )

    def post(self, url: str, data: Any) -> Any:
        return self.send("post", url, data)

    def patch(self, url: str, data: Any) -> Any:
        return self.send("patch", url, data)

    def delete(self, url: str) -> Any:
        return self.send("delete", url)


def ids(resposta: Any) -> list[int]:
    return [item["id"] for item in resposta.json()]

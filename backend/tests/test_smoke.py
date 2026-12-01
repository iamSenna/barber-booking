"""Testes de fumaça: o projeto sobe, conversa com o Postgres e não tem migration pendente."""

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client


@pytest.mark.django_db
def test_banco_migrado() -> None:
    assert get_user_model().objects.count() == 0


@pytest.mark.django_db
def test_sem_migration_pendente() -> None:
    call_command("makemigrations", "--check", "--dry-run", verbosity=0)


@pytest.mark.django_db
def test_admin_responde(client: Client) -> None:
    response = client.get("/admin/login/")
    assert response.status_code == 200

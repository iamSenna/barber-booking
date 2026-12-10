"""Issue #5: conta por barbearia, login por telefone no tenant do host, sessão presa ao host."""

import logging
import os
import time as time_module
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client
from redis.exceptions import ConnectionError as RedisConnectionError

from accounts.models import Role, User
from accounts.views import LoginThrottle
from tenants import tenant_context
from tenants.models import Tenant

CSRF = "/api/v1/auth/csrf"
LOGIN = "/api/v1/auth/login"
LOGOUT = "/api/v1/auth/logout"
ME = "/api/v1/auth/me"
HEALTH = "/api/v1/health"
PHONE = "+5511999990001"
SENHA = "corte-e-barba-2026"


@pytest.fixture(autouse=True)
def _limpa_throttle() -> None:
    # O throttle do login conta por IP no Redis compartilhado entre os testes.
    cache.clear()


@pytest.fixture
def ryu(db: None) -> Tenant:
    return Tenant.objects.create(slug="ryu", name="Barbearia do Ryu")


@pytest.fixture
def ken(db: None) -> Tenant:
    return Tenant.objects.create(slug="ken", name="Ken Cortes")


@pytest.fixture
def conta_ryu(ryu: Tenant) -> User:
    """Quem entra por senha é a equipe (ADR 0005): uma profissional da barbearia."""
    return User.objects.create_user(
        PHONE, SENHA, tenant=ryu, name="Chun-Li", role=Role.PROFESSIONAL
    )


@pytest.fixture
def cliente_ryu(ryu: Tenant) -> User:
    """Cliente com senha definida (como alguém faria pelo admin): ela não serve para entrar."""
    return User.objects.create_user("+5511999990009", SENHA, tenant=ryu, name="Sakura")


@pytest.fixture
def admin_plataforma(db: None) -> User:
    return User.objects.create_superuser("+5511999990000", SENHA, name="Senna")


def login(client: Client, host: str, phone: str = PHONE, password: str = SENHA) -> Any:
    """Fluxo real da SPA: pega o cookie CSRF, manda o header, faz o POST."""
    client.get(CSRF, HTTP_HOST=host)
    token = client.cookies["csrftoken"].value
    return client.post(
        LOGIN,
        {"phone": phone, "password": password},
        content_type="application/json",
        HTTP_HOST=host,
        HTTP_X_CSRFTOKEN=token,
    )


# --- model ---------------------------------------------------------------------------------


def test_user_model_e_o_customizado() -> None:
    assert get_user_model() is User
    assert User.USERNAME_FIELD == "login_key"


def test_mesmo_telefone_em_duas_barbearias_sao_duas_contas(ryu: Tenant, ken: Tenant) -> None:
    conta_ryu = User.objects.create_user(PHONE, "senha-do-ryu-1", tenant=ryu)
    conta_ken = User.objects.create_user(PHONE, "senha-do-ken-2", tenant=ken)

    assert conta_ryu.pk != conta_ken.pk
    assert conta_ryu.login_key == f"{ryu.pk}:{PHONE}"
    assert conta_ken.login_key == f"{ken.pk}:{PHONE}"
    assert conta_ryu.check_password("senha-do-ryu-1")
    assert not conta_ken.check_password("senha-do-ryu-1")
    assert User.objects.filter(phone=PHONE).count() == 2


def test_telefone_e_unico_dentro_da_barbearia(ryu: Tenant) -> None:
    User.objects.create_user(PHONE, SENHA, tenant=ryu)
    # pelo save(): full_clean enxerga a chave repetida antes do banco
    with pytest.raises(ValidationError):
        User.objects.create_user(PHONE, SENHA, tenant=ryu)
    # por fora do save(): a constraint segura
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.bulk_create([User(tenant=ryu, phone=PHONE, login_key="x")])


@pytest.mark.django_db
@pytest.mark.parametrize(
    "phone", ["11999990001", "+55 11 99999-0001", "+0123", "+" + "9" * 16, "+551199999000\u0661"]
)
def test_telefone_precisa_ser_e164(ryu: Tenant, phone: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        User.objects.create_user(phone, SENHA, tenant=ryu)
    assert excinfo.value.error_dict["phone"][0].code == "invalid_phone"


def test_senha_e_guardada_com_argon2(conta_ryu: User) -> None:
    assert conta_ryu.password.startswith("argon2$")
    assert conta_ryu.role == Role.PROFESSIONAL
    assert conta_ryu.is_platform is False
    assert str(conta_ryu) == "Chun-Li"


def test_conta_de_tenant_nao_pode_ser_staff(ryu: Tenant) -> None:
    key = f"{ryu.pk}:{PHONE}"
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.bulk_create([User(tenant=ryu, phone=PHONE, login_key=key, is_staff=True)])


def test_banco_recusa_telefone_papel_ou_chave_errados(ryu: Tenant) -> None:
    # bulk_create()/update() não passam pelo save(): as check constraints seguram.
    errados = [
        User(tenant=ryu, phone="11999990001", login_key=f"{ryu.pk}:11999990001"),
        User(tenant=ryu, phone=PHONE, login_key=f"{ryu.pk}:{PHONE}", role="admin"),
        User(tenant=ryu, phone=PHONE, login_key="x"),
        User(tenant=None, phone=PHONE, login_key=f"{ryu.pk}:{PHONE}"),
    ]
    for user in errados:
        with pytest.raises(IntegrityError), transaction.atomic():
            User.objects.bulk_create([user])
    conta = User.objects.create_user(PHONE, SENHA, tenant=ryu)
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.filter(pk=conta.pk).update(phone="+5511999990002")


def test_trocar_telefone_atualiza_a_chave_mesmo_com_update_fields(conta_ryu: User) -> None:
    conta_ryu.phone = "+5511999990002"
    conta_ryu.save(update_fields=["phone"])
    conta_ryu.refresh_from_db()
    assert conta_ryu.login_key == f"{conta_ryu.tenant_id}:+5511999990002"


def test_conta_de_barbearia_nao_tem_permissao_do_django(conta_ryu: User) -> None:
    grupo = Group.objects.create(name="tudo")
    grupo.permissions.set(Permission.objects.all())
    conta_ryu.groups.add(grupo)
    conta_ryu.user_permissions.set(Permission.objects.all())
    assert conta_ryu.get_all_permissions() == set()
    assert not conta_ryu.has_perm("accounts.view_user")
    assert not conta_ryu.has_module_perms("accounts")


def test_conta_da_plataforma(admin_plataforma: User) -> None:
    assert admin_plataforma.tenant is None
    assert admin_plataforma.is_platform
    assert admin_plataforma.login_key == "platform:+5511999990000"
    assert admin_plataforma.is_staff and admin_plataforma.is_superuser
    # dois telefones iguais na plataforma também não podem (nulls_distinct=False)
    with pytest.raises(ValidationError):
        User.objects.create_platform_user("+5511999990000", SENHA)


@pytest.mark.django_db
def test_createsuperuser_pede_so_o_telefone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(os.environ, "DJANGO_SUPERUSER_PASSWORD", SENHA)
    call_command("createsuperuser", interactive=False, login_key="+5511999990002", verbosity=0)
    user = User.objects.get(phone="+5511999990002")
    assert user.is_platform and user.is_superuser
    assert user.login_key == "platform:+5511999990002"
    assert user.check_password(SENHA)
    # A chave completa também é aceita.
    call_command(
        "createsuperuser", interactive=False, login_key="platform:+5511999990003", verbosity=0
    )
    assert User.objects.get(phone="+5511999990003").login_key == "platform:+5511999990003"


# --- login pelo host -----------------------------------------------------------------------


@pytest.mark.django_db
def test_login_no_host_da_barbearia(conta_ryu: User) -> None:
    client = Client(enforce_csrf_checks=True)
    response = login(client, "ryu.localhost")
    assert response.status_code == 200, response.content
    assert response.json() == {
        "id": conta_ryu.pk,
        "phone": PHONE,
        "name": "Chun-Li",
        "role": "professional",
    }
    assert "sessionid" in client.cookies
    # Sem Domain: o navegador prende o cookie ao host exato.
    assert client.cookies["sessionid"]["domain"] == ""
    assert client.cookies["sessionid"]["httponly"]

    me = client.get(ME, HTTP_HOST="ryu.localhost")
    assert me.status_code == 200
    assert me.json()["phone"] == PHONE


@pytest.mark.django_db
def test_login_exige_csrf(conta_ryu: User) -> None:
    client = Client(enforce_csrf_checks=True)
    response = client.post(
        LOGIN,
        {"phone": PHONE, "password": SENHA},
        content_type="application/json",
        HTTP_HOST="ryu.localhost",
    )
    assert response.status_code == 403


@pytest.mark.django_db
def test_login_recusa_senha_errada_e_conta_de_outra_barbearia(
    conta_ryu: User, ken: Tenant, client: Client
) -> None:
    errada = login(client, "ryu.localhost", password="outra-senha-99")  # noqa: S106
    assert errada.status_code == 400
    assert errada.json() == {"detail": "Telefone ou senha inválidos."}
    # A conta existe no ryu, não no ken: mesmo telefone e senha não entram em ken.localhost.
    assert login(client, "ken.localhost").status_code == 400
    assert "sessionid" not in client.cookies


@pytest.mark.django_db
def test_conta_de_plataforma_nao_loga_em_host_de_tenant(
    admin_plataforma: User, ryu: Tenant, client: Client
) -> None:
    assert login(client, "ryu.localhost", phone="+5511999990000").status_code == 400
    assert login(client, "localhost", phone="+5511999990000").status_code == 200


@pytest.mark.django_db
def test_conta_de_tenant_nao_loga_em_host_da_plataforma(conta_ryu: User, client: Client) -> None:
    assert login(client, "localhost").status_code == 400


@pytest.mark.django_db
def test_cliente_de_barbearia_nao_loga_por_senha(cliente_ryu: User, client: Client) -> None:
    """ADR 0005, item 1: a rota de login é só de dono e profissional; a senha do cliente,
    mesmo correta, é recusada como se estivesse errada."""
    assert cliente_ryu.check_password(SENHA)
    recusado = login(client, "ryu.localhost", phone=cliente_ryu.phone)
    assert recusado.status_code == 400
    assert recusado.json() == {"detail": "Telefone ou senha inválidos."}
    assert "sessionid" not in client.cookies


@pytest.mark.django_db
def test_recusa_custa_um_hash_tambem_para_conta_sem_senha(
    conta_ryu: User, ryu: Tenant, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Conta sem senha utilizável (cliente da ADR 0005) e telefone inexistente gastam o mesmo
    hash de uma conferência real: pelo tempo da recusa não se descobre quem tem conta."""
    from accounts import backends

    sem_senha = User.objects.create_user("+5511999990009", None, tenant=ryu, role=Role.CLIENT)
    custos: list[str] = []
    monkeypatch.setattr(backends, "_mesmo_custo", lambda password: custos.append(password))

    assert login(client, "ryu.localhost", phone="+5511999990099").status_code == 400
    assert login(client, "ryu.localhost", phone=sem_senha.phone).status_code == 400
    assert custos == [SENHA, SENHA]
    # Conta com senha confere a senha de verdade: o custo é o próprio `check_password`.
    assert login(client, "ryu.localhost", phone=conta_ryu.phone).status_code == 200
    assert custos == [SENHA, SENHA]


@pytest.mark.django_db
def test_cliente_nasce_sem_senha_utilizavel(ryu: Tenant) -> None:
    cliente = User.objects.create_user("+5511999990008", None, tenant=ryu, role=Role.CLIENT)
    assert not cliente.has_usable_password()


@pytest.mark.django_db
def test_sessao_de_uma_barbearia_e_recusada_na_outra(
    conta_ryu: User, ken: Tenant, client: Client
) -> None:
    assert login(client, "ryu.localhost").status_code == 200
    # O Client do Django manda o cookie para qualquer host, como um atacante faria.
    recusado = client.get(ME, HTTP_HOST="ken.localhost")
    assert recusado.status_code == 403
    # A sessão foi encerrada, não só ignorada: nem no host certo ela vale mais.
    assert client.get(ME, HTTP_HOST="ryu.localhost").status_code == 403


@pytest.mark.django_db
def test_sessao_de_plataforma_e_recusada_em_host_de_tenant(
    admin_plataforma: User, ryu: Tenant, client: Client
) -> None:
    client.force_login(admin_plataforma)
    assert client.get(ME, HTTP_HOST="localhost").status_code == 200
    assert client.get(ME, HTTP_HOST="ryu.localhost").status_code == 403


@pytest.mark.django_db
def test_health_nao_derruba_a_sessao(conta_ryu: User, client: Client) -> None:
    assert login(client, "ryu.localhost").status_code == 200
    assert client.get(HEALTH, HTTP_HOST="ryu.localhost").status_code == 200
    assert client.get(ME, HTTP_HOST="ryu.localhost").status_code == 200


@pytest.mark.django_db
def test_login_tem_limite_por_ip(conta_ryu: User, client: Client) -> None:
    for _ in range(10):
        assert login(client, "ryu.localhost", password="errada-1234").status_code == 400  # noqa: S106
    bloqueado = login(client, "ryu.localhost")
    assert bloqueado.status_code == 429
    assert "Retry-After" in bloqueado.headers


@pytest.mark.django_db
def test_login_limite_conta_com_incr_atomico(conta_ryu: User, client: Client) -> None:
    """A chave da janela guarda um inteiro incrementado (`INCR`), não a lista de carimbos do
    `SimpleRateThrottle`: tentativas simultâneas não leem a mesma contagem velha."""
    antes = int(time_module.time() // 60)
    for _ in range(3):
        assert login(client, "ryu.localhost", password="errada-1234").status_code == 400  # noqa: S106
    # A janela (minuto) pode virar durante o teste: aceita a de antes ou a de depois.
    janelas = {antes, int(time_module.time() // 60)}
    contagens = {j: cache.get(f"throttle_auth.login_127.0.0.1:{j}") for j in janelas}
    assert sum(c or 0 for c in contagens.values()) == 3 and all(
        isinstance(c, int) for c in contagens.values() if c is not None
    )
    chave = next(f"throttle_auth.login_127.0.0.1:{j}" for j, c in contagens.items() if c)
    redis = cache._cache.get_client(chave)  # type: ignore[attr-defined]
    assert 0 < redis.ttl(cache.make_key(chave)) <= 61


def test_login_tentativas_simultaneas_nao_passam_do_limite() -> None:
    """Pedidos paralelos na borda do limite: o `INCR` dá a cada um uma contagem distinta, então
    exatamente `num_requests` passam, sem o ler-e-gravar da lista de carimbos (issue #33)."""
    throttle = LoginThrottle()
    chave = "throttle_auth.login_teste-paralelo:0"
    with ThreadPoolExecutor(max_workers=8) as pool:
        contagens = list(pool.map(lambda _: throttle._contar(chave), range(30)))
    assert sorted(contagens) == list(range(1, 31))
    assert sum(c <= throttle.num_requests for c in contagens) == throttle.num_requests
    redis = cache._cache.get_client(chave)  # type: ignore[attr-defined]
    assert 0 < redis.ttl(cache.make_key(chave)) <= 61


class _RedisFora:
    def add(self, *args: Any, **kwargs: Any) -> bool:
        raise RedisConnectionError("fora do ar")

    incr = add


@pytest.mark.django_db
def test_login_sem_redis_segue_e_avisa(
    conta_ryu: User,
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Redis fora: o login continua (senha certa 200, errada 400) e fica um aviso no log,
    em vez de 500."""
    monkeypatch.setattr(LoginThrottle, "cache", _RedisFora())
    with caplog.at_level(logging.WARNING, logger="core.throttling"):
        assert login(client, "ryu.localhost").status_code == 200
        assert login(client, "ryu.localhost", password="errada-1234").status_code == 400  # noqa: S106
    assert "sem Redis" in caplog.text


@pytest.mark.django_db
def test_logout(conta_ryu: User, client: Client) -> None:
    assert login(client, "ryu.localhost").status_code == 200
    assert client.post(LOGOUT, HTTP_HOST="ryu.localhost").status_code == 204
    assert client.get(ME, HTTP_HOST="ryu.localhost").status_code == 403
    # sem sessão, logout é 403 (IsAuthenticated), não 500
    assert client.post(LOGOUT, HTTP_HOST="ryu.localhost").status_code == 403


@pytest.mark.django_db
def test_me_sem_sessao(client: Client, ryu: Tenant) -> None:
    assert client.get(ME, HTTP_HOST="ryu.localhost").status_code == 403


# --- admin ---------------------------------------------------------------------------------


@pytest.mark.django_db
def test_admin_loga_com_telefone_no_host_da_plataforma(
    admin_plataforma: User, client: Client
) -> None:
    response = client.post(
        "/admin/login/",
        {"username": "+5511999990000", "password": SENHA, "next": "/admin/"},
        HTTP_HOST="localhost",
    )
    assert response.status_code == 302
    assert response["Location"] == "/admin/"
    assert client.get("/admin/accounts/user/", HTTP_HOST="localhost").status_code == 200
    assert client.get("/admin/accounts/user/add/", HTTP_HOST="localhost").status_code == 200
    assert (
        client.get(
            f"/admin/accounts/user/{admin_plataforma.pk}/change/", HTTP_HOST="localhost"
        ).status_code
        == 200
    )


@pytest.mark.django_db
def test_admin_cria_conta_de_barbearia(admin_plataforma: User, ryu: Tenant, client: Client) -> None:
    client.force_login(admin_plataforma)
    response = client.post(
        "/admin/accounts/user/add/",
        {
            "tenant": ryu.pk,
            "phone": "+5511988880000",
            "name": "Ryu",
            "role": "owner",
            "password1": SENHA,
            "password2": SENHA,
            "usable_password": "true",
        },
        HTTP_HOST="localhost",
    )
    assert response.status_code == 302, response.content.decode()[:2000]
    dono = User.objects.get(phone="+5511988880000")
    assert dono.tenant == ryu and dono.role == Role.OWNER and dono.check_password(SENHA)
    with tenant_context(ryu):
        assert dono.login_key == f"{ryu.pk}:+5511988880000"


@pytest.mark.django_db
def test_admin_cria_conta_da_plataforma_com_acesso(admin_plataforma: User, client: Client) -> None:
    client.force_login(admin_plataforma)
    response = client.post(
        "/admin/accounts/user/add/",
        {
            "tenant": "",
            "phone": "+5511977770000",
            "name": "Suporte",
            "role": "client",
            "password1": SENHA,
            "password2": SENHA,
            "usable_password": "true",
            "is_staff": "on",
        },
        HTTP_HOST="localhost",
    )
    assert response.status_code == 302, response.content.decode()[:2000]
    suporte = User.objects.get(phone="+5511977770000")
    assert suporte.is_platform and suporte.is_staff and not suporte.is_superuser
    # Conta da plataforma entra por senha qualquer que seja o `role` (ADR 0005, item 1).
    assert login(Client(), "localhost", phone="+5511977770000").status_code == 200


@pytest.mark.django_db
def test_admin_nao_poe_conta_de_barbearia_em_grupo(
    admin_plataforma: User, conta_ryu: User, client: Client
) -> None:
    grupo = Group.objects.create(name="equipe")
    client.force_login(admin_plataforma)
    response = client.post(
        f"/admin/accounts/user/{conta_ryu.pk}/change/",
        {
            "tenant": conta_ryu.tenant_id,
            "phone": conta_ryu.phone,
            "name": conta_ryu.name,
            "role": conta_ryu.role,
            "is_active": "on",
            "groups": [grupo.pk],
        },
        HTTP_HOST="localhost",
    )
    assert response.status_code == 200
    assert "não entra em grupo" in response.content.decode()
    assert conta_ryu.groups.count() == 0

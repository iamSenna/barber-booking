"""Conta por barbearia (ADR 0003, item 1).

Uma pessoa com o mesmo telefone em duas barbearias são duas contas, com senhas e históricos
separados. O Django exige um `USERNAME_FIELD` único na tabela, então a chave de login é
`<tenant_id>:<phone>` (ou `platform:<phone>` para contas da plataforma, que só existem no
admin). É só uma chave técnica: nenhuma tela mostra isso.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, ClassVar

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import CharField, F, Q, Value
from django.db.models.functions import Cast, Coalesce, Concat
from django.utils.crypto import salted_hmac

from tenants.models import Tenant

PLATFORM_KEY_PREFIX = "platform"

# E.164: `+` seguido de 8 a 15 dígitos ASCII, sem zero à esquerda (`+5511999999999`).
PHONE_REGEX = r"^\+[1-9][0-9]{7,14}$"
validate_e164 = RegexValidator(
    PHONE_REGEX,
    "Use o telefone no formato internacional, só dígitos: +5511999999999.",
    code="invalid_phone",
)


def make_login_key(tenant_id: int | None, phone: str) -> str:
    prefix = PLATFORM_KEY_PREFIX if tenant_id is None else str(tenant_id)
    return f"{prefix}:{phone}"


class Role(models.TextChoices):
    CLIENT = "client", "cliente"
    PROFESSIONAL = "professional", "profissional"
    OWNER = "owner", "dono"


class UserManager(BaseUserManager["User"]):
    """Cria contas de tenant e de plataforma; `createsuperuser` passa por aqui."""

    use_in_migrations = True

    def _create(
        self, tenant: Tenant | None, phone: str, password: str | None, **extra: Any
    ) -> User:
        user = self.model(tenant=tenant, phone=phone.strip(), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(
        self, phone: str, password: str | None = None, *, tenant: Tenant, **extra: Any
    ) -> User:
        extra.setdefault("role", Role.CLIENT)
        return self._create(tenant, phone, password, **extra)

    def create_platform_user(self, phone: str, password: str | None = None, **extra: Any) -> User:
        return self._create(None, phone, password, **extra)

    def create_superuser(self, login_key: str, password: str | None = None, **extra: Any) -> User:
        # `createsuperuser` entrega o valor digitado como `login_key`; aceitamos o telefone
        # puro (`+5511999999999`) ou a chave completa (`platform:+5511999999999`).
        phone = login_key.split(":", 1)[1] if ":" in login_key else login_key
        extra.update(is_staff=True, is_superuser=True)
        return self.create_platform_user(phone, password, **extra)

    def get_by_natural_key(self, username: str | None) -> User:
        key = username or ""
        if ":" not in key:
            key = make_login_key(None, key)
        return self.get(login_key=key)


class User(AbstractBaseUser, PermissionsMixin):
    tenant = models.ForeignKey(
        Tenant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="users",
        help_text="Vazio só para contas da plataforma, que existem apenas no admin.",
    )
    phone = models.CharField("telefone", max_length=16, validators=[validate_e164])
    name = models.CharField("nome", max_length=120, blank=True)
    role = models.CharField("papel", max_length=12, choices=Role.choices, default=Role.CLIENT)
    # Chave técnica única: `<tenant_id>:<phone>` ou `platform:<phone>`. É o USERNAME_FIELD,
    # então é o que o `createsuperuser` pede; para ele, basta digitar o telefone.
    login_key = models.CharField(
        "telefone (conta da plataforma)", max_length=80, unique=True, editable=False
    )
    is_active = models.BooleanField("ativo", default=True)
    # Incrementada pelo banco até em alterações em lote. Não volta ao valor
    # anterior na reativação ou na devolução de um telefone.
    auth_revision = models.PositiveBigIntegerField(default=0, db_default=0, editable=False)
    # Acesso ao admin: só contas da plataforma (constraint abaixo).
    is_staff = models.BooleanField("equipe da plataforma", default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects: ClassVar[UserManager] = UserManager()

    USERNAME_FIELD = "login_key"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    class Meta:
        verbose_name = "conta"
        verbose_name_plural = "contas"
        ordering = ["login_key"]
        constraints = [
            # Regra de negócio explícita, além do login_key: um telefone por barbearia.
            # `nulls_distinct=False` faz valer também entre contas da plataforma.
            models.UniqueConstraint(
                fields=["tenant", "phone"],
                name="accounts_user_tenant_phone_uniq",
                nulls_distinct=False,
            ),
            # Permissões finas do Django ficam só na plataforma (ADR 0003).
            models.CheckConstraint(
                condition=Q(tenant__isnull=True) | Q(is_staff=False, is_superuser=False),
                name="accounts_user_staff_only_platform",
            ),
            # O banco repete o que o save() garante, para bulk_create()/update() e SQL direto:
            # telefone E.164, papel conhecido e login_key sempre igual a tenant + telefone.
            models.CheckConstraint(
                condition=Q(phone__regex=PHONE_REGEX), name="accounts_user_phone_e164"
            ),
            models.CheckConstraint(
                condition=Q(role__in=Role.values), name="accounts_user_role_known"
            ),
            models.CheckConstraint(
                condition=Q(
                    login_key=Concat(
                        Coalesce(Cast("tenant_id", CharField()), Value(PLATFORM_KEY_PREFIX)),
                        Value(":"),
                        F("phone"),
                    )
                ),
                name="accounts_user_login_key_matches",
            ),
            # Alvo da FK composta (customer_id, tenant_id) de scheduling.Booking (migration
            # 0004 da agenda): o banco recusa reserva com cliente de outra barbearia.
            models.UniqueConstraint(fields=["id", "tenant"], name="accounts_user_id_tenant"),
        ]

    def __str__(self) -> str:
        return self.name or self.phone

    @property
    def is_platform(self) -> bool:
        return self.tenant_id is None

    def clean(self) -> None:
        super().clean()
        self.phone = self.phone.strip()
        self.login_key = make_login_key(self.tenant_id, self.phone)
        if self.pk is not None and self.role == Role.CLIENT and self._has_active_professional():
            raise ValidationError(
                {
                    "role": "Esta conta está ligada a um profissional ativo do catálogo; "
                    "desative o profissional antes de torná-la cliente."
                }
            )

    def _has_active_professional(self) -> bool:
        """Relação reversa do catálogo (`Professional.user`), lida do banco, não do cache.

        Enquanto houver um profissional ativo ligado a esta conta, ela não volta a ser
        cliente, senão o catálogo listaria um "profissional" que não pode nem entrar na agenda.
        """
        try:
            field: Any = type(self)._meta.get_field("professional")
        except FieldDoesNotExist:
            return False
        professional: type[models.Model] = field.related_model
        # `_base_manager` não filtra por tenant: isto roda no admin da plataforma, sem tenant.
        return bool(professional._base_manager.filter(user_id=self.pk, is_active=True).exists())

    def _session_revision(self, password_hash: str) -> str:
        if self.auth_revision == 0:
            return password_hash
        return salted_hmac(
            "accounts.session_revision",
            str(self.auth_revision),
            secret=password_hash,
            algorithm="sha256",
        ).hexdigest()

    def get_session_auth_hash(self) -> str:
        return self._session_revision(super().get_session_auth_hash())

    def get_session_auth_fallback_hash(self) -> Iterable[str]:
        for previous in super().get_session_auth_fallback_hash():
            yield self._session_revision(previous)

    @property
    def customer_session_id(self) -> str:
        """A sessão verificada perde validade na troca de número, tenant ou papel."""
        return salted_hmac(
            "accounts.verified_customer",
            f"{self.pk}:{self.login_key}:{self.role}",
            algorithm="sha256",
        ).hexdigest()

    def save(self, *args: Any, **kwargs: Any) -> None:
        # Vale para admin, shell, createsuperuser e services: a chave e as validações
        # (telefone E.164, telefone único na barbearia) nunca ficam para trás.
        self.phone = self.phone.strip()
        self.login_key = make_login_key(self.tenant_id, self.phone)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and {"phone", "tenant", "tenant_id"} & set(update_fields):
            kwargs["update_fields"] = {*update_fields, "login_key"}
        self.full_clean()
        super().save(*args, **kwargs)

    # Permissões do Django (grupos, permissões diretas, admin) são só da plataforma; uma conta
    # de barbearia nunca resolve permissão nenhuma por aqui, mesmo que alguém lhe dê um grupo.
    def get_user_permissions(self, obj: Any = None) -> set[str]:
        return super().get_user_permissions(obj) if self.is_platform else set()

    def get_group_permissions(self, obj: Any = None) -> set[str]:
        return super().get_group_permissions(obj) if self.is_platform else set()

    def get_all_permissions(self, obj: Any = None) -> set[str]:
        return super().get_all_permissions(obj) if self.is_platform else set()

    def has_perm(self, perm: str, obj: Any = None) -> bool:
        return self.is_platform and super().has_perm(perm, obj)

    def has_module_perms(self, app_label: str) -> bool:
        return self.is_platform and super().has_module_perms(app_label)

    def natural_key(self) -> tuple[str]:
        return (self.login_key,)

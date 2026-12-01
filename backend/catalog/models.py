"""Catálogo da barbearia (issue #12): quem atende e o que se vende.

Tudo da v0.2 (disponibilidade, reserva, horários livres) aponta para estes dois models, por
isso nenhum deles é apagado pela API nem pelo admin: o dono desativa (`is_active=False`) e o
histórico fica.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from decimal import Decimal
from typing import Any, ClassVar

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from accounts.models import Role, User
from tenants.context import require_tenant
from tenants.models import TenantManager, TenantModel, TenantQuerySet

# Duração em minutos: de 5 min a 8 h. Slots da #15 trabalham em múltiplos disso.
MIN_DURATION = 5
MAX_DURATION = 480
ZERO = Decimal("0")

# Nome sem espaço nas pontas e não vazio: o que o `clean_fields()` garante, repetido no banco
# para `update()`/SQL direto não gravarem `" Corte "` ao lado de `"Corte"` nem um nome em branco.
TRIMMED_NAME_REGEX = r"^\S(.*\S)?$"

ACCOUNT_ROLE_MESSAGE = "A conta precisa ter papel profissional ou dono, não cliente."


class CatalogQuerySet(TenantQuerySet):
    """Escritas em lote passam pela mesma validação do `save()` (`full_clean()`).

    O catálogo é pequeno (dezenas de linhas por barbearia), então validar objeto a objeto
    custa pouco e fecha o caminho que `bulk_create()`/`bulk_update()` abririam para nome em
    branco, nome repetido ou conta de outro papel.
    """

    def bulk_create(self, objs: Iterable[Any], *args: Any, **kwargs: Any) -> list[Any]:
        objs = list(objs)
        current = require_tenant()
        for obj in objs:
            if obj.tenant_id is None:
                obj.tenant = current
            obj.full_clean()
        return super().bulk_create(objs, *args, **kwargs)

    def bulk_update(
        self, objs: Iterable[Any], fields: Iterable[str], *args: Any, **kwargs: Any
    ) -> int:
        objs = list(objs)
        for obj in objs:
            obj.full_clean()
        return super().bulk_update(objs, fields, *args, **kwargs)

    def update(self, **kwargs: Any) -> int:
        # O tenant da FK é conferido no TenantQuerySet; o papel da conta só aqui.
        validate_update = getattr(self.model, "validate_update", None)
        if validate_update is not None:
            validate_update(kwargs)
        return super().update(**kwargs)


class CatalogManager(TenantManager[Any]):
    queryset_class = CatalogQuerySet


class CatalogModel(TenantModel):
    """`TenantModel` que valida tudo no `save()`, como o `Tenant` e o `User` fazem.

    Subclasses declaram `name_field` (o nome visível, único por barbearia), a constraint que
    o banco usa para essa unicidade e a mensagem do erro, para a API responder 400 no campo
    também quando duas requisições simultâneas disputam o mesmo nome.
    """

    name_field: ClassVar[str]
    name_unique_constraint: ClassVar[str]
    name_taken_message: ClassVar[str]

    objects: ClassVar[CatalogManager] = CatalogManager()

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        # O tenant entra antes do full_clean() para a validação não acusar campo vazio;
        # o TenantModel.save() confere de novo que é o corrente.
        if self.tenant_id is None:
            self.tenant = require_tenant()
        self.full_clean()
        super().save(*args, **kwargs)

    def clean_fields(self, exclude: Collection[str] | None = None) -> None:
        # Normaliza antes de validar: `"  "` vira `""` e cai na regra de campo obrigatório.
        value = getattr(self, self.name_field)
        if isinstance(value, str):
            setattr(self, self.name_field, value.strip())
        super().clean_fields(exclude)

    def clean(self) -> None:
        super().clean()
        name = getattr(self, self.name_field)
        # Erro no campo, não em `__all__`: a constraint (tenant, nome) fica de guarda.
        repetido = type(self).objects.filter(**{self.name_field: name}).exclude(pk=self.pk)
        if repetido.exists():
            raise ValidationError({self.name_field: self.name_taken_message})


def validate_professional_account(user: User | None, tenant_id: Any) -> None:
    """Conta ligada a um profissional: desta barbearia e com papel profissional ou dono."""
    if user is None:
        return
    if user.tenant_id != tenant_id:
        raise ValidationError({"user": "A conta não é desta barbearia."})
    if user.role == Role.CLIENT:
        raise ValidationError({"user": ACCOUNT_ROLE_MESSAGE})


class Professional(CatalogModel):
    """Quem atende.

    `user` é a conta de login (papel `professional`, ou `owner` quando o dono também atende)
    e pode ficar vazia: o dono cadastra um barbeiro sem login e cuida da agenda dele.
    Enquanto o profissional estiver ativo, a conta não volta a ser cliente (`User.clean()`).
    """

    name_field = "display_name"
    name_unique_constraint = "catalog_professional_name_uniq"
    name_taken_message = "Já existe um profissional com este nome."

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="professional",
        verbose_name="conta",
    )
    display_name = models.CharField("nome de exibição", max_length=80)
    is_active = models.BooleanField("ativo", default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "profissional"
        verbose_name_plural = "profissionais"
        ordering = ["display_name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "display_name"], name="catalog_professional_name_uniq"
            ),
            models.CheckConstraint(
                condition=Q(display_name__regex=TRIMMED_NAME_REGEX),
                name="catalog_professional_name_trimmed",
            ),
            # Alvo da FK composta (professional_id, tenant_id) de ServiceProfessional
            # (migration 0002): o banco recusa ligar serviço a profissional de outra barbearia.
            models.UniqueConstraint(fields=["id", "tenant"], name="catalog_professional_id_tenant"),
        ]

    def __str__(self) -> str:
        return self.display_name

    def clean(self) -> None:
        super().clean()
        validate_professional_account(self.user, self.tenant_id or require_tenant().pk)

    @classmethod
    def validate_update(cls, kwargs: dict[str, Any]) -> None:
        """`Professional.objects.update(user=...)` obedece à mesma regra de papel do `save()`."""
        user = kwargs.get("user")
        if user is None and kwargs.get("user_id") is not None:
            user = User.objects.filter(pk=kwargs["user_id"]).first()
        validate_professional_account(user, require_tenant().pk)


class Service(CatalogModel):
    """O que se vende: nome, duração e preço. `professionals` vazio = qualquer um atende."""

    name_field = "name"
    name_unique_constraint = "catalog_service_name_uniq"
    name_taken_message = "Já existe um serviço com este nome."

    name = models.CharField("nome", max_length=80)
    duration_minutes = models.PositiveSmallIntegerField(
        "duração (min)",
        validators=[MinValueValidator(MIN_DURATION), MaxValueValidator(MAX_DURATION)],
    )
    price = models.DecimalField(
        "preço", max_digits=7, decimal_places=2, validators=[MinValueValidator(ZERO)]
    )
    is_active = models.BooleanField("ativo", default=True)
    professionals: models.ManyToManyField[Professional, ServiceProfessional] = (
        models.ManyToManyField(
            Professional,
            through="ServiceProfessional",
            related_name="services",
            blank=True,
            verbose_name="restrito a",
        )
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "serviço"
        verbose_name_plural = "serviços"
        ordering = ["name", "id"]
        # O banco repete as regras do save(), para update()/bulk_create()/SQL direto.
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="catalog_service_name_uniq"),
            models.CheckConstraint(
                condition=Q(name__regex=TRIMMED_NAME_REGEX), name="catalog_service_name_trimmed"
            ),
            models.CheckConstraint(
                condition=Q(duration_minutes__gte=MIN_DURATION, duration_minutes__lte=MAX_DURATION),
                name="catalog_service_duration_range",
            ),
            models.CheckConstraint(condition=Q(price__gte=0), name="catalog_service_price_gte_0"),
            models.UniqueConstraint(fields=["id", "tenant"], name="catalog_service_id_tenant"),
        ]

    def __str__(self) -> str:
        return self.name


class ServiceProfessional(TenantModel):
    """Tabela da restrição serviço → profissionais.

    Tem `tenant` para o manager filtrar e para o `save()`/`bulk_create()` do TenantModel
    recusarem FK de outra barbearia; a migration 0002 repete isso no banco com FKs compostas
    `(service_id, tenant_id)` e `(professional_id, tenant_id)`.
    """

    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="+")
    professional = models.ForeignKey(Professional, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["service", "professional"], name="catalog_service_professional_uniq"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.service_id} → {self.professional_id}"

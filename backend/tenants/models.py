"""Tenant e a base dos models de negócio (ADR 0002, itens 1, 3 e 5)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, ClassVar, TypeVar, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q, QuerySet

from .context import TenantMismatch, require_tenant

# Rótulos que nunca viram slug de tenant: o host com eles é da plataforma.
RESERVED_SLUGS: frozenset[str] = frozenset(
    {"www", "api", "admin", "painel", "hml", "static", "media"}
)

# Um rótulo de DNS: minúsculas, dígitos e hífen, sem começar nem terminar com hífen.
SLUG_REGEX = r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
SLUG_PATTERN = re.compile(SLUG_REGEX)

validate_slug_label = RegexValidator(
    SLUG_PATTERN,
    "Use só letras minúsculas, dígitos e hífen (até 63 caracteres), sem hífen nas pontas.",
    code="invalid_label",
)


def validate_not_reserved(value: str) -> None:
    if value in RESERVED_SLUGS:
        raise ValidationError(
            "%(value)s é reservado para a plataforma.", code="reserved", params={"value": value}
        )


MAX_NOTICE_MINUTES = 7 * 24 * 60  # uma semana
MAX_HORIZON_DAYS = 365
MAX_CANCEL_HOURS = 7 * 24  # uma semana


def validate_timezone(value: str) -> None:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValidationError(
            "%(value)s não é um fuso horário IANA válido.",
            code="invalid_timezone",
            params={"value": value},
        ) from None


class Tenant(models.Model):
    """Uma barbearia. O `slug` é o primeiro rótulo do host: `ryu.<dominio>` → `ryu`."""

    slug = models.SlugField(
        max_length=63,
        unique=True,
        validators=[validate_slug_label, validate_not_reserved],
    )
    name = models.CharField(max_length=120)
    timezone = models.CharField(
        max_length=64, default="America/Sao_Paulo", validators=[validate_timezone]
    )
    # Tokens do tema (cores, fontes, raio) que o front aplica como variáveis CSS no boot.
    theme = models.JSONField(default=dict, blank=True)
    # Regras de reserva pelo link (#15): quanto antes o cliente tem que marcar e até quando.
    booking_min_notice_minutes = models.PositiveIntegerField(
        "antecedência mínima (min)",
        default=60,
        validators=[MaxValueValidator(MAX_NOTICE_MINUTES)],
    )
    booking_horizon_days = models.PositiveSmallIntegerField(
        "horizonte (dias)",
        default=30,
        validators=[MinValueValidator(1), MaxValueValidator(MAX_HORIZON_DAYS)],
    )
    # Até quantas horas antes do horário o cliente ainda cancela ou remarca sozinho (#16).
    # Zero: até o horário começar. Dono e profissional não têm prazo (`forcar` nos services).
    booking_cancel_min_hours = models.PositiveSmallIntegerField(
        "cancelamento até (h antes)",
        default=2,
        validators=[MaxValueValidator(MAX_CANCEL_HOURS)],
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["slug"]
        # O banco repete as regras do slug, para `update()`, `bulk_create()` e SQL direto
        # não gravarem um rótulo inválido ou reservado. O fuso só é validado no save().
        constraints = [
            models.CheckConstraint(
                condition=Q(slug__regex=SLUG_REGEX), name="tenant_slug_is_dns_label"
            ),
            models.CheckConstraint(
                condition=~Q(slug__in=sorted(RESERVED_SLUGS)), name="tenant_slug_not_reserved"
            ),
            models.CheckConstraint(
                condition=Q(booking_min_notice_minutes__lte=MAX_NOTICE_MINUTES),
                name="tenant_booking_notice_range",
            ),
            models.CheckConstraint(
                condition=Q(
                    booking_horizon_days__gte=1, booking_horizon_days__lte=MAX_HORIZON_DAYS
                ),
                name="tenant_booking_horizon_range",
            ),
            models.CheckConstraint(
                condition=Q(booking_cancel_min_hours__lte=MAX_CANCEL_HOURS),
                name="tenant_booking_cancel_range",
            ),
        ]

    def __str__(self) -> str:
        return self.slug

    def save(self, *args: Any, **kwargs: Any) -> None:
        # Slug reservado ou fuso inválido nunca chegam ao banco, venham do admin,
        # de um comando ou de um shell.
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def tzinfo(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


TenantModelT = TypeVar("TenantModelT", bound="TenantModel")


def _tenant_fk_fields(model: type[models.Model]) -> list[models.ForeignKey[Any, Any]]:
    """FKs do model (fora `tenant`) que apontam para outro `TenantModel`."""
    return [
        f
        for f in model._meta.concrete_fields
        if isinstance(f, models.ForeignKey)
        and f.name != "tenant"
        and isinstance(f.related_model, type)
        and issubclass(f.related_model, TenantModel)
    ]


def _check_same_tenant(objs: Iterable[TenantModel], tenant: Tenant) -> None:
    """Preenche `tenant` nos objetos sem um e recusa qualquer um de outro tenant."""
    for obj in objs:
        if obj.tenant_id is None:
            obj.tenant = tenant
        elif obj.tenant_id != tenant.pk:
            raise TenantMismatch(
                f"{type(obj).__name__} pertence ao tenant {obj.tenant_id}, "
                f"mas o corrente é {tenant.pk}"
            )


def _related_mismatch(model: type[models.Model], field_name: str, related_tenant_id: Any) -> None:
    raise TenantMismatch(
        f"{model.__name__}.{field_name} aponta para um registro de outro tenant "
        f"({related_tenant_id})"
    )


def _check_related_tenants(
    model: type[TenantModel],
    objs: Iterable[TenantModel],
    tenant: Tenant,
    only: Iterable[str] | None = None,
) -> None:
    """Toda FK para outro `TenantModel`, em todos os objetos, aponta para `tenant`.

    Uma consulta por FK, não por objeto, para servir também às escritas em lote (o caminho do
    `ManyToManyField.set()/add()` com `through` passa por `bulk_create()`). `only` limita aos
    campos nomeados (`bulk_update()`).
    """
    fields = _tenant_fk_fields(model)
    if only is not None:
        wanted = set(only)
        fields = [f for f in fields if f.name in wanted or f.attname in wanted]
    for field in fields:
        pending: set[Any] = set()
        for obj in objs:
            related_id = getattr(obj, field.attname)
            if related_id is None:
                continue
            if field.is_cached(obj):
                if getattr(obj, field.name).tenant_id != tenant.pk:
                    _related_mismatch(model, field.name, getattr(obj, field.name).tenant_id)
            else:
                pending.add(related_id)
        if pending:
            # `_tenant_fk_fields` já garantiu que o alvo é um TenantModel.
            related_model = cast(type[TenantModel], field.related_model)
            found = dict(
                related_model.all_tenants.filter(pk__in=pending).values_list("pk", "tenant_id")
            )
            for related_id in pending:
                if found.get(related_id) != tenant.pk:
                    _related_mismatch(model, field.name, found.get(related_id))


def _related_tenant_id(field: models.ForeignKey[Any, Any], value: Any) -> Any:
    """Tenant do alvo de uma FK dado como instância ou como id (para `update(fk=...)`)."""
    if value is None:
        return None
    if isinstance(value, models.Model):
        return getattr(value, "tenant_id", None)
    related_model = cast(type[TenantModel], field.related_model)
    return related_model.all_tenants.filter(pk=value).values_list("tenant_id", flat=True).first()


class TenantQuerySet(QuerySet[Any]):
    """QuerySet já filtrado pelo tenant corrente, que também protege as escritas em lote.

    Nenhum caminho de escrita pelo manager padrão muda o tenant de um registro nem o liga,
    por FK, a um registro de outro tenant: `update()`, `bulk_create()` e `bulk_update()`
    conferem as FKs para outros `TenantModel` como o `save()` faz.
    """

    def update(self, **kwargs: Any) -> int:
        if "tenant" in kwargs or "tenant_id" in kwargs:
            raise TenantMismatch("não se move registro de tenant com update()")
        current = require_tenant()
        for field in _tenant_fk_fields(self.model):
            for key in (field.name, field.attname):
                if key in kwargs and kwargs[key] is not None:
                    related_tenant_id = _related_tenant_id(field, kwargs[key])
                    if related_tenant_id != current.pk:
                        _related_mismatch(self.model, field.name, related_tenant_id)
        return super().update(**kwargs)

    def bulk_create(self, objs: Iterable[Any], *args: Any, **kwargs: Any) -> list[Any]:
        objs = list(objs)
        current = require_tenant()
        _check_same_tenant(objs, current)
        _check_related_tenants(self.model, objs, current)
        return super().bulk_create(objs, *args, **kwargs)

    def bulk_update(
        self, objs: Iterable[Any], fields: Iterable[str], *args: Any, **kwargs: Any
    ) -> int:
        fields = list(fields)
        if "tenant" in fields or "tenant_id" in fields:
            raise TenantMismatch("não se move registro de tenant com bulk_update()")
        objs = list(objs)
        current = require_tenant()
        _check_same_tenant(objs, current)
        _check_related_tenants(self.model, objs, current, only=fields)
        return super().bulk_update(objs, fields, *args, **kwargs)


class TenantManager(models.Manager[TenantModelT]):
    """Manager padrão: só enxerga o tenant corrente e recusa operar sem um ativo."""

    queryset_class: type[TenantQuerySet] = TenantQuerySet

    def get_queryset(self) -> TenantQuerySet:
        qs: TenantQuerySet = self.queryset_class(self.model, using=self._db)
        return qs.filter(tenant=require_tenant())

    def raw(self, *args: Any, **kwargs: Any) -> Any:
        # O filtro do manager não entra em SQL escrito à mão; use `all_tenants.raw()`
        # com `WHERE tenant_id = %s` explícito.
        raise TenantMismatch("raw() não aplica o filtro de tenant; use all_tenants.raw()")


class TenantModel(models.Model):
    """Base de todo model de negócio: `tenant` obrigatório e manager filtrado.

    `objects` filtra pelo tenant corrente. `all_tenants` é explícito e serve ao admin,
    a migrations de dados e a relatórios da plataforma; toda ocorrência fora desses lugares
    precisa de justificativa no PR.

    Garantias de escrita, sempre contra o tenant corrente: `save()` preenche o tenant,
    recusa gravar em outro, insere (nunca sobrescreve por pk) quando o objeto é novo e
    confere que toda FK para outro `TenantModel` aponta para o mesmo tenant; `delete()`
    recusa apagar registro de outro tenant; `update()`, `bulk_create()` e `bulk_update()`
    pelo manager padrão não mudam nem misturam tenant.
    """

    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+", editable=False)

    objects: ClassVar[TenantManager[Any]] = TenantManager()
    all_tenants: ClassVar[models.Manager[Any]] = models.Manager()

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        current = require_tenant()
        _check_same_tenant([self], current)
        _check_related_tenants(type(self), [self], current)
        if self._state.adding and self.pk is not None:
            # Objeto novo com pk informada: insere ou falha, em vez de atualizar (e tomar)
            # uma linha de outro tenant com essa pk.
            kwargs["force_insert"] = True
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        current = require_tenant()
        if self.tenant_id != current.pk:
            raise TenantMismatch(
                f"{type(self).__name__} pertence ao tenant {self.tenant_id}, "
                f"mas o corrente é {current.pk}"
            )
        return super().delete(*args, **kwargs)


class ValidatingTenantQuerySet(TenantQuerySet):
    """Escritas em lote passam pela mesma validação do `save()` (`full_clean()`).

    Para tabelas pequenas por barbearia (catálogo, agenda): validar objeto a objeto custa
    pouco e fecha o caminho que `bulk_create()`/`bulk_update()` abririam para dados que o
    `clean()` recusa. `update()` chama `Model.validate_update(kwargs)`, se o model definir.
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
        # O tenant das FKs é conferido no TenantQuerySet; as regras do model só aqui.
        validate_update = getattr(self.model, "validate_update", None)
        if validate_update is not None:
            validate_update(kwargs)
        return super().update(**kwargs)


class ValidatingTenantManager(TenantManager[Any]):
    queryset_class = ValidatingTenantQuerySet


class ValidatedTenantModel(TenantModel):
    """`TenantModel` que valida tudo no `save()`, como o `Tenant` e o `User` fazem.

    `constraint_errors` mapeia o nome de uma constraint do banco para `{campo: mensagem}`:
    a API responde 400 nesse campo também quando duas requisições simultâneas passam pelo
    `clean()` e uma perde na constraint (nome repetido, janela começando no mesmo horário).
    """

    constraint_errors: ClassVar[dict[str, dict[str, str]]] = {}

    objects: ClassVar[ValidatingTenantManager] = ValidatingTenantManager()

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        # O tenant entra antes do full_clean() para a validação não acusar campo vazio;
        # o TenantModel.save() confere de novo que é o corrente.
        if self.tenant_id is None:
            self.tenant = require_tenant()
        self.full_clean()
        super().save(*args, **kwargs)

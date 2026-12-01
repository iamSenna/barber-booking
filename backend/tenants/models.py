"""Tenant e a base dos models de negócio (ADR 0002, itens 1, 3 e 5)."""

from __future__ import annotations

import re
from typing import Any, ClassVar, TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import QuerySet

from .context import TenantMismatch, require_tenant

# Rótulos que nunca viram slug de tenant: o host com eles é da plataforma.
RESERVED_SLUGS: frozenset[str] = frozenset(
    {"www", "api", "admin", "painel", "hml", "static", "media"}
)

# Um rótulo de DNS: minúsculas, dígitos e hífen, sem começar nem terminar com hífen.
SLUG_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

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
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["slug"]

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


class TenantManager(models.Manager[TenantModelT]):
    """Manager padrão: só enxerga o tenant corrente e recusa operar sem um ativo."""

    def get_queryset(self) -> QuerySet[TenantModelT]:
        return super().get_queryset().filter(tenant=require_tenant())


class TenantModel(models.Model):
    """Base de todo model de negócio: `tenant` obrigatório e manager filtrado.

    `objects` filtra pelo tenant corrente. `all_tenants` é explícito e serve ao admin,
    a migrations de dados e a relatórios da plataforma; toda ocorrência fora desses lugares
    precisa de justificativa no PR.
    """

    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+", editable=False)

    objects: ClassVar[TenantManager[Any]] = TenantManager()
    all_tenants: ClassVar[models.Manager[Any]] = models.Manager()

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        current = require_tenant()
        if self.tenant_id is None:
            self.tenant = current
        elif self.tenant_id != current.pk:
            raise TenantMismatch(
                f"{type(self).__name__} pertence ao tenant {self.tenant_id}, "
                f"mas o corrente é {current.pk}"
            )
        super().save(*args, **kwargs)

"""Catálogo da barbearia (issue #12): quem atende e o que se vende.

Tudo da v0.2 (disponibilidade, reserva, horários livres) aponta para estes dois models, por
isso nenhum deles é apagado pela API: o dono desativa (`is_active=False`) e o histórico fica.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from accounts.models import Role
from tenants.context import require_tenant
from tenants.models import TenantModel

# Duração em minutos: de 5 min a 8 h. Slots da #15 trabalham em múltiplos disso.
MIN_DURATION = 5
MAX_DURATION = 480
ZERO = Decimal("0")


class CatalogModel(TenantModel):
    """`TenantModel` que valida tudo no `save()`, como o `Tenant` e o `User` fazem."""

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        # O tenant entra antes do full_clean() para a validação não acusar campo vazio;
        # o TenantModel.save() confere de novo que é o corrente.
        if self.tenant_id is None:
            self.tenant = require_tenant()
        self.full_clean()
        super().save(*args, **kwargs)


class Professional(CatalogModel):
    """Quem atende.

    `user` é a conta de login (papel `professional`, ou `owner` quando o dono também atende)
    e pode ficar vazia: o dono cadastra um barbeiro sem login e cuida da agenda dele.
    """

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
        ]

    def __str__(self) -> str:
        return self.display_name

    def clean(self) -> None:
        super().clean()
        self.display_name = self.display_name.strip()
        # Erro no campo, não em `__all__`: a constraint (tenant, display_name) fica de guarda.
        repetido = Professional.objects.filter(display_name=self.display_name).exclude(pk=self.pk)
        if repetido.exists():
            raise ValidationError({"display_name": "Já existe um profissional com este nome."})
        user = self.user
        if user is None:
            return
        tenant_id = self.tenant_id or require_tenant().pk
        if user.tenant_id != tenant_id:
            raise ValidationError({"user": "A conta não é desta barbearia."})
        if user.role == Role.CLIENT:
            raise ValidationError(
                {"user": "A conta precisa ter papel profissional ou dono, não cliente."}
            )


class Service(CatalogModel):
    """O que se vende: nome, duração e preço. `professionals` vazio = qualquer um atende."""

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
                condition=Q(duration_minutes__gte=MIN_DURATION, duration_minutes__lte=MAX_DURATION),
                name="catalog_service_duration_range",
            ),
            models.CheckConstraint(condition=Q(price__gte=0), name="catalog_service_price_gte_0"),
        ]

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        super().clean()
        self.name = self.name.strip()
        if Service.objects.filter(name=self.name).exclude(pk=self.pk).exists():
            raise ValidationError({"name": "Já existe um serviço com este nome."})


class ServiceProfessional(TenantModel):
    """Tabela da restrição serviço → profissionais, com `tenant` para o manager filtrar e o
    `save()` do TenantModel recusar FK de outra barbearia."""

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

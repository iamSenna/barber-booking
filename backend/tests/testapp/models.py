"""Models de negócio mínimos, só para os testes do `TenantModel`. Não existem fora dos testes."""

from django.db import models

from tenants.models import TenantModel


class Note(TenantModel):
    title = models.CharField(max_length=50)

    class Meta:
        # Chave de negócio sempre composta com o tenant (ADR 0002, item 1).
        constraints = [
            models.UniqueConstraint(fields=["tenant", "title"], name="testapp_note_title_uniq")
        ]

    def __str__(self) -> str:
        return self.title


class Tag(TenantModel):
    """Aponta para outro `TenantModel`, para provar que a FK não cruza tenants."""

    note = models.ForeignKey(Note, on_delete=models.CASCADE, related_name="tags")
    label = models.CharField(max_length=30)

    def __str__(self) -> str:
        return self.label

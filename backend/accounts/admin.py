from typing import Any

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm
from django.core.exceptions import ValidationError

from .models import User


class UserCreationForm(AdminUserCreationForm):
    class Meta:
        model = User
        fields = ("tenant", "phone", "name", "role", "is_staff", "is_superuser")


class UserEditForm(UserChangeForm):  # type: ignore[type-arg]
    class Meta:
        model = User
        fields = "__all__"

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if cleaned.get("tenant") is not None and cleaned.get("groups"):
            raise ValidationError({"groups": "Conta de barbearia não entra em grupo do Django."})
        return cleaned


@admin.register(User)
class UserAdmin(DjangoUserAdmin):  # type: ignore[type-arg]
    add_form = UserCreationForm
    form = UserEditForm
    list_display = ("phone", "name", "tenant", "role", "is_active", "is_staff", "created_at")
    list_filter = ("tenant", "role", "is_active", "is_staff")
    search_fields = ("phone", "name", "tenant__slug")
    ordering = ("tenant__slug", "phone")
    readonly_fields = ("login_key", "last_login", "created_at")
    autocomplete_fields = ("tenant",)
    fieldsets = (
        (None, {"fields": ("tenant", "phone", "name", "role", "password")}),
        ("Plataforma", {"fields": ("is_active", "is_staff", "is_superuser", "groups")}),
        ("Registro", {"fields": ("login_key", "last_login", "created_at")}),
    )
    add_fieldsets = (
        (None, {"fields": ("tenant", "phone", "name", "role", "password1", "password2")}),
        # Só para conta sem tenant: o banco recusa is_staff/is_superuser em conta de barbearia.
        ("Plataforma", {"fields": ("is_staff", "is_superuser")}),
    )

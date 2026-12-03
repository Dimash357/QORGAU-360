from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.utils.translation import gettext_lazy as _

from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ("username", "get_full_name", "role", "on_duty", "is_active", "is_demo")
    list_filter = ("role", "on_duty", "is_active", "is_demo")
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        (_("Профиль"), {"fields": ("first_name", "last_name", "email", "phone")}),
        (_("Роль и уведомления"), {"fields": ("role", "on_duty", "telegram_chat_id")}),
        (_("Доступ"), {"fields": ("is_active", "is_superuser", "last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("username", "role", "password1", "password2")}),
    )
    readonly_fields = ("last_login", "date_joined")

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.translation import gettext_lazy as _


class Role(models.TextChoices):
    ADMIN = "admin", _("Администратор")
    DISPATCHER = "dispatcher", _("Диспетчер")
    SECURITY = "security", _("Сотрудник охраны")
    MEDICAL = "medical", _("Медицинский персонал")
    STUDENT = "student", _("Студент")
    POLICE = "police", _("Участковый полиции")


STAFF_ROLES = {Role.ADMIN, Role.DISPATCHER, Role.SECURITY, Role.MEDICAL, Role.POLICE}
COORDINATOR_ROLES = {Role.ADMIN, Role.DISPATCHER}
RESPONDER_ROLES = {Role.SECURITY, Role.MEDICAL}


class User(AbstractUser):
    role = models.CharField(_("роль"), max_length=20, choices=Role.choices, default=Role.STUDENT)
    phone = models.CharField(_("служебный телефон"), max_length=32, blank=True)
    telegram_chat_id = models.CharField(
        _("Telegram chat ID"),
        max_length=32,
        blank=True,
        help_text=_("Числовой ID чата для служебных уведомлений."),
    )
    on_duty = models.BooleanField(_("на смене"), default=True)
    is_demo = models.BooleanField(_("демо-аккаунт"), default=False, editable=False)
    # Raising it ends every session of the user (lost phone, "log out everywhere").
    session_epoch = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        verbose_name = _("пользователь")
        verbose_name_plural = _("пользователи")

    def __str__(self):
        return self.get_full_name() or self.username

    def save(self, *args, **kwargs):
        # Django Admin access follows the role; superusers are always administrators.
        if self.is_superuser:
            self.role = Role.ADMIN
        self.is_staff = self.role == Role.ADMIN
        super().save(*args, **kwargs)

    @property
    def is_campus_staff(self) -> bool:
        return self.is_active and self.role in STAFF_ROLES

    @property
    def is_coordinator(self) -> bool:
        """Dispatchers and administrators coordinate all incidents."""
        return self.is_active and self.role in COORDINATOR_ROLES

    @property
    def is_responder(self) -> bool:
        return self.is_active and self.role in RESPONDER_ROLES

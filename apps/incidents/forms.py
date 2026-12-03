from django import forms
from django.core.validators import RegexValidator
from django.utils.translation import gettext_lazy as _

from apps.campus.models import Zone

from .models import Category, Priority, Status

phone_validator = RegexValidator(r"^\+?[0-9 ()\-]{6,20}$", _("Введите номер телефона цифрами, например +7 700 123 45 67."))


class ZoneChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, zone):
        return f"{zone.floor.label} — {zone.name}"


class ReportForm(forms.Form):
    category = forms.ChoiceField(choices=Category.choices, widget=forms.RadioSelect, label=_("Что случилось?"))
    zone = ZoneChoiceField(queryset=Zone.objects.none(), required=False, label=_("Где вы находитесь"))
    location_note = forms.CharField(
        max_length=200, required=False, label=_("Уточнение места"),
        widget=forms.TextInput(attrs={"placeholder": _("Например: у окна, возле лифта")}),
    )
    description = forms.CharField(
        max_length=1000, required=False, label=_("Описание"),
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": _("Коротко: что произошло, сколько человек нуждается в помощи")}),
    )
    contact_phone = forms.CharField(
        max_length=20, required=False, validators=[phone_validator], label=_("Телефон для связи"),
        widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "tel", "inputmode": "tel"}),
    )
    submission_key = forms.UUIDField(widget=forms.HiddenInput)
    # Honeypot for naive bots: hidden from people, must stay empty.
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def __init__(self, *args, zones=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["zone"].queryset = zones if zones is not None else Zone.objects.none()

    def clean(self):
        data = super().clean()
        if not data.get("zone") and not data.get("location_note", "").strip():
            self.add_error("location_note", _("Выберите зону или опишите, где вы находитесь."))
        return data

    @property
    def is_spam(self) -> bool:
        return bool(self.data.get("website"))


class StatusForm(forms.Form):
    status = forms.ChoiceField(choices=Status.choices)
    comment = forms.CharField(max_length=1000, required=False)


class CommentForm(forms.Form):
    text = forms.CharField(max_length=1000, label=_("Комментарий"), widget=forms.Textarea(attrs={"rows": 2}))


class PriorityForm(forms.Form):
    priority = forms.ChoiceField(choices=Priority.choices)


class AssignForm(forms.Form):
    assignee = forms.IntegerField()


class DashboardFilterForm(forms.Form):
    VIEW_CHOICES = [
        ("active", _("Активные")),
        ("new", _("Новые")),
        ("in_progress", _("В работе")),
        ("closed", _("Завершённые")),
        ("all", _("Все")),
    ]
    view = forms.ChoiceField(choices=VIEW_CHOICES, required=False)
    category = forms.ChoiceField(choices=[("", _("Все категории"))] + list(Category.choices), required=False)
    q = forms.CharField(max_length=60, required=False)
    floor = forms.IntegerField(required=False)

from django import forms
from django.utils.translation import gettext_lazy as _


class ThresholdForm(forms.Form):
    warn_threshold = forms.FloatField(label=_("Порог предупреждения"), min_value=0, max_value=150)
    alarm_threshold = forms.FloatField(label=_("Порог тревоги"), min_value=0, max_value=150)

    def clean(self):
        data = super().clean()
        if data.get("warn_threshold") is not None and data.get("alarm_threshold") is not None:
            if data["warn_threshold"] > data["alarm_threshold"]:
                raise forms.ValidationError(_("Порог предупреждения должен быть не выше порога тревоги."))
        return data

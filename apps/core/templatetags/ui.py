import re

from django import template
from django.templatetags.static import static
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext as _

register = template.Library()

ICON_NAME = re.compile(r"^[a-z0-9-]+$")


@register.simple_tag
def icon(name: str, css: str = "") -> str:
    """Inline reference to a Lucide icon from the local SVG sprite."""
    if not ICON_NAME.match(name):
        raise template.TemplateSyntaxError(f"Invalid icon name: {name!r}")
    return format_html(
        '<svg class="icon {}" aria-hidden="true" focusable="false"><use href="{}#i-{}"></use></svg>',
        css,
        static("icons/sprite.svg"),
        name,
    )


@register.filter
def ago(value) -> str:
    """Compact elapsed time for dispatcher lists: «только что», «7 мин», «3 ч», «12.03»."""
    if not value:
        return ""
    seconds = int((timezone.now() - value).total_seconds())
    if seconds < 60:
        return _("только что")
    if seconds < 3600:
        return _("%(n)s мин") % {"n": seconds // 60}
    if seconds < 86400:
        return _("%(n)s ч") % {"n": seconds // 3600}
    return timezone.localtime(value).strftime("%d.%m")


@register.filter
def duration(start, end) -> str:
    """Minutes between two timestamps, for reaction times."""
    if not start or not end:
        return ""
    minutes = max(0, int((end - start).total_seconds() // 60))
    if minutes < 60:
        return _("%(n)s мин") % {"n": minutes}
    return _("%(h)s ч %(m)s мин") % {"h": minutes // 60, "m": minutes % 60}


@register.filter
def seconds(value) -> str:
    """Seconds as «45 с», «3 мин 20 с» or «1 ч 5 мин» (analytics)."""
    if value is None:
        return "—"
    total = int(round(float(value)))
    if total < 60:
        return _("%(s)s с") % {"s": total}
    if total < 3600:
        return _("%(m)s мин %(s)s с") % {"m": total // 60, "s": total % 60}
    return _("%(h)s ч %(m)s мин") % {"h": total // 3600, "m": total % 3600 // 60}

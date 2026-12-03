from django.contrib import admin
from django.templatetags.static import static
from django.urls import include, path
from django.views.generic import RedirectView

from apps.core.views import home

admin.site.site_header = "QORGAU 360 — администрирование"
admin.site.site_title = "QORGAU 360"
admin.site.index_title = "Управление данными"

urlpatterns = [
    path("", home, name="home"),
    path("", include("apps.incidents.urls")),
    path("", include("apps.emergency.urls")),
    path("manage/", include("apps.campus.urls")),
    path("accounts/", include("apps.accounts.urls")),
    path("admin/", admin.site.urls),
    path("favicon.ico", RedirectView.as_view(url=static("img/mark.svg"), permanent=True)),
]

handler403 = "apps.core.views.permission_denied"
handler404 = "apps.core.views.page_not_found"

from django.contrib import admin
from django.templatetags.static import static
from django.urls import include, path
from django.views.generic import RedirectView

from apps.core.views import demo, demo_action, healthz, home, offline, service_worker

admin.site.site_header = "QORGAU 360 — администрирование"
admin.site.site_title = "QORGAU 360"
admin.site.index_title = "Управление данными"

urlpatterns = [
    path("", home, name="home"),
    path("healthz", healthz, name="healthz"),
    path("sw.js", service_worker, name="service_worker"),
    path("offline/", offline, name="offline"),
    path("demo/", demo, name="demo"),
    path("demo/<slug:action>/", demo_action, name="demo_action"),
    path("", include("apps.incidents.urls")),
    path("", include("apps.emergency.urls")),
    path("", include("apps.iot.urls")),
    path("", include("apps.robots.urls")),
    path("", include("apps.analytics.urls")),
    path("manage/", include("apps.campus.urls")),
    path("accounts/", include("apps.accounts.urls")),
    path("admin/", admin.site.urls),
    path("favicon.ico", RedirectView.as_view(url=static("img/mark.svg"), permanent=True)),
]

handler403 = "apps.core.views.permission_denied"
handler404 = "apps.core.views.page_not_found"

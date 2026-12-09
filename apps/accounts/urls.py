from django.contrib.auth import views as auth_views
from django.urls import path

from .views import ThrottledLoginView, logout_everywhere, set_duty

app_name = "accounts"

urlpatterns = [
    path("login/", ThrottledLoginView.as_view(), name="login"),
    path("duty/", set_duty, name="duty"),
    path("logout-everywhere/", logout_everywhere, name="logout_everywhere"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
]

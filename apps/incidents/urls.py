from django.urls import path

from apps.robots.guard import robots_enabled

from . import views_dispatch, views_public

app_name = "incidents"

urlpatterns = [
    path("q/<str:token>/", views_public.report, name="report"),
    path("help/", views_public.report, name="report_manual"),
    path("t/<str:token>/", views_public.track, name="track"),
    path("t/<str:token>/status/", views_public.track_status, name="track_status"),
    path("dispatch/", views_dispatch.dashboard, name="dashboard"),
    path("dispatch/feed/", views_dispatch.feed, name="feed"),
    path("dispatch/incidents/<str:code>/", views_dispatch.detail, name="detail"),
    path("dispatch/incidents/<str:code>/card/", views_dispatch.card, name="card"),
    path("dispatch/incidents/<str:code>/status/", views_dispatch.change_status, name="change_status"),
    path("dispatch/incidents/<str:code>/assign/", views_dispatch.assign, name="assign"),
    path("dispatch/incidents/<str:code>/priority/", views_dispatch.set_priority, name="set_priority"),
    path("dispatch/incidents/<str:code>/police/", views_dispatch.police_handoff, name="police_handoff"),
    path("dispatch/incidents/<str:code>/police/ack/", views_dispatch.police_ack, name="police_ack"),
    path("dispatch/incidents/<str:code>/robot/", robots_enabled(views_dispatch.robot_send), name="robot_send"),
    path("dispatch/incidents/<str:code>/robot/stop/", robots_enabled(views_dispatch.robot_stop), name="robot_stop"),
    path("dispatch/incidents/<str:code>/comment/", views_dispatch.comment, name="comment"),
]

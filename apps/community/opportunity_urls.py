from django.urls import path

from . import opportunity_views as views

app_name = "opportunities"

urlpatterns = [
    path("", views.index, name="index"),
    path("new/", views.create, name="create"),
    path("roundup/", views.roundup, name="roundup"),
    path("<uuid:pk>/", views.detail, name="detail"),
    path("<uuid:pk>/edit/", views.edit, name="edit"),
    path("<uuid:pk>/close/", views.toggle_closed, name="toggle_closed"),
    path("<uuid:pk>/delete/", views.delete, name="delete"),
]

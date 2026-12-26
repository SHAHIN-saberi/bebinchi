"""Catalog routes (§16.10): list, detail, owner photo bytes."""

from django.urls import path

from apps.api.accounts.views import MyPhotoRawView

from . import views

app_name = "catalog"

urlpatterns = [
    path("titles/", views.TitleListView.as_view(), name="title-list"),
    path("titles/<uuid:title_id>/", views.TitleDetailView.as_view(), name="title-detail"),
    path("titles/<uuid:title_id>/poster/", views.TitlePosterView.as_view(), name="title-poster"),
    path("profile/photo/", MyPhotoRawView.as_view(), name="profile-photo"),
]

"""Recommendation routes (§16.10)."""

from django.urls import path

from . import views

app_name = "recommendations"

urlpatterns = [
    path("recommendations/", views.RecommendationView.as_view(), name="list"),
]

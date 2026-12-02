"""Event and rating routes (§16.10). Comments have their own app."""

from django.urls import path

from . import views

app_name = "interactions"

urlpatterns = [
    path("interactions/events/", views.EventBatchView.as_view(), name="event-batch"),
    path("ratings/", views.RatingView.as_view(), name="rating"),
]

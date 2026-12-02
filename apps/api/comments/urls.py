"""Comment routes (§16.10)."""

from django.urls import path

from . import views

app_name = "comments"

urlpatterns = [
    path("titles/<uuid:title_id>/comments/",
         views.CommentCollectionView.as_view(), name="comment-collection"),
    path("comments/<uuid:comment_id>/",
         views.CommentDetailView.as_view(), name="comment-detail"),
]

"""Management routes (§16.10). Mounted under `/api/management/`."""

from django.urls import path

from . import views

app_name = "management"

urlpatterns = [
    path("accounts/", views.AccountListView.as_view(), name="account-list"),
    path("accounts/<uuid:account_id>/", views.AccountDetailView.as_view(),
         name="account-detail"),
    path("accounts/<uuid:account_id>/display-name/",
         views.AccountDisplayNameView.as_view(), name="account-display-name"),
    path("accounts/<uuid:account_id>/photo/", views.AccountPhotoView.as_view(),
         name="account-photo"),
    path("comments/", views.ModerationQueueView.as_view(), name="moderation-queue"),
    path("comments/<uuid:comment_id>/decision/",
         views.ModerationDecisionView.as_view(), name="moderation-decision"),
    path("comments/<uuid:comment_id>/body/",
         views.ModerationBodyView.as_view(), name="moderation-body"),
    path("audit/", views.AuditListView.as_view(), name="audit"),
    path("archive/", views.ArchiveCreateView.as_view(), name="archive-create"),
    path("archive/<str:archive_id>/", views.ArchiveDownloadView.as_view(),
         name="archive-download"),
    path("archive/<str:archive_id>/restore/", views.ArchiveRestoreView.as_view(),
         name="archive-restore"),
]

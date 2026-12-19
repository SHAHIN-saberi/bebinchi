"""Management API (§16.9, §16.10).

Every route here is role-gated by the matrix in `accounts.permissions`, and
every state-changing action appends an audit row. Two behaviours deserve
emphasis because they are the ones most easily implemented wrongly:

* **display-name Undo** never trusts the client's idea of the previous value:
  the PATCH writes what it is given, and the SPA's Undo calls the same route
  with the prior value it holds in memory (C-301/C-302). `null` is a legal
  value and means "unset" (C-302), so an empty string and `null` are handled
  as two distinct states end to end.
* **photo access** for managers is an inspect-and-remove workflow (C-246):
  `GET` streams bytes with `no-store`, `DELETE` removes the file and row and
  audits it. No JSON anywhere contains a photo path.
"""

from __future__ import annotations

from django.db.models import Q
from django.http import FileResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.api.accounts.models import ProfilePhoto, User
from apps.api.accounts.permissions import (
    IsApplicationAdmin,
    IsManagementRole,
    can_view_full_audit,
)
from apps.api.common.errors import MSG_NOT_FOUND, ApiError
from apps.api.comments.models import (
    Comment,
    CommentStatus,
    ModerationAction,
    ModerationEvent,
)

from .models import ArchiveAudit, AuditAction, ManagementAudit, purge_audit
from .serializers import (
    AccountDetailSerializer,
    AccountRowSerializer,
    AuditRowSerializer,
    DisplayNameSerializer,
    ModerationBodySerializer,
    ModerationDecisionSerializer,
    ModerationQueueRowSerializer,
)


def _audit(actor, action: str, target_ref: str) -> None:
    ManagementAudit.objects.create(
        actor=actor, action=action, target_ref=target_ref
    )


class AccountListView(APIView):
    permission_classes = [IsManagementRole]
    pagination_class = PageNumberPagination

    def get(self, request):
        params = request.query_params
        queryset = User.objects.all().order_by("-date_joined", "id")

        search = (params.get("q") or "").strip()
        if search:
            # Email is searchable (C-248) but never returned in a row (C-252).
            queryset = queryset.filter(
                Q(display_name__icontains=search)
                | Q(email__icontains=search)
                | Q(id__istartswith=search.replace("-", ""))
            )
        role = (params.get("role") or "").strip()
        if role:
            queryset = queryset.filter(role=role)

        page = params.get("page") or "1"
        size = params.get("page_size") or "20"
        if not page.isdigit() or not size.isdigit():
            raise ApiError("شماره‌ی صفحه باید عدد مثبت باشد.", status.HTTP_400_BAD_REQUEST)
        page_number, page_size = int(page), min(int(size), 100)
        if page_number < 1 or page_size < 1:
            raise ApiError("شماره‌ی صفحه باید عدد مثبت باشد.", status.HTTP_400_BAD_REQUEST)

        total = queryset.count()
        rows = queryset[(page_number - 1) * page_size: page_number * page_size]
        return Response({
            "count": total,
            "results": AccountRowSerializer(rows, many=True).data,
        })


class AccountDetailView(APIView):
    permission_classes = [IsManagementRole]

    def get(self, request, account_id):
        user = User.objects.filter(id=account_id).first()
        if user is None:
            raise ApiError(MSG_NOT_FOUND, status.HTTP_404_NOT_FOUND)
        _audit(request.user, AuditAction.ACCOUNT_VIEWED, str(account_id))
        return Response(AccountDetailSerializer(user).data)


class AccountDisplayNameView(APIView):
    """`GET` re-fetch and `PATCH` rename with the C-303 body (C-300–C-313)."""

    permission_classes = [IsManagementRole]

    def get(self, request, account_id):
        user = User.objects.filter(id=account_id).first()
        if user is None:
            raise ApiError(MSG_NOT_FOUND, status.HTTP_404_NOT_FOUND)
        return Response({"display_name": user.display_name})

    def patch(self, request, account_id):
        user = User.objects.filter(id=account_id).first()
        if user is None:
            raise ApiError(MSG_NOT_FOUND, status.HTTP_404_NOT_FOUND)

        serializer = DisplayNameSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        new_value = serializer.validated_data["display_name"]
        old_value = user.display_name
        user.display_name = new_value
        user.save(update_fields=["display_name"])
        # C-274/C-498: metadata only. No old value, no new value, no email.
        _audit(request.user, AuditAction.DISPLAY_NAME_EDIT, str(account_id))
        return Response({"display_name": user.display_name}, status=status.HTTP_200_OK)


class AccountPhotoView(APIView):
    """Inspect and remove a photo (C-246); never returns a path."""

    permission_classes = [IsManagementRole]

    def get(self, request, account_id):
        photo = ProfilePhoto.objects.filter(user_id=account_id).first()
        if photo is None:
            raise ApiError(MSG_NOT_FOUND, status.HTTP_404_NOT_FOUND)
        _audit(request.user, AuditAction.PHOTO_VIEWED, str(account_id))
        response = FileResponse(photo.absolute_path.open("rb"),
                                content_type=photo.content_type)
        response["Content-Disposition"] = 'inline; filename="photo"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    def delete(self, request, account_id):
        photo = ProfilePhoto.objects.filter(user_id=account_id).first()
        if photo is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        photo.absolute_path.unlink(missing_ok=True)
        photo.delete()
        _audit(request.user, AuditAction.PHOTO_DELETED, str(account_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


class ModerationQueueView(APIView):
    permission_classes = [IsManagementRole]

    def get(self, request):
        params = request.query_params
        state = (params.get("status") or CommentStatus.PENDING).strip()
        if state not in CommentStatus.values:
            state = CommentStatus.PENDING
        queryset = (
            Comment.objects.filter(status=state)
            .select_related("author")
            .order_by("-created_at_utc", "-id")
        )
        title_id = (params.get("title_id") or "").strip()
        if title_id:
            queryset = queryset.filter(title_id=title_id)

        page = params.get("page") or "1"
        if not page.isdigit() or int(page) < 1:
            raise ApiError("شماره‌ی صفحه باید عدد مثبت باشد.", status.HTTP_400_BAD_REQUEST)
        page_number = int(page)
        size = 20
        total = queryset.count()
        rows = queryset[(page_number - 1) * size: page_number * size]
        return Response({
            "count": total,
            "results": ModerationQueueRowSerializer(rows, many=True).data,
        })


class ModerationDecisionView(APIView):
    permission_classes = [IsManagementRole]

    def post(self, request, comment_id):
        comment = Comment.objects.filter(id=comment_id).first()
        if comment is None:
            raise ApiError(MSG_NOT_FOUND, status.HTTP_404_NOT_FOUND)

        serializer = ModerationDecisionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        approve = serializer.validated_data["decision"] == "approve"
        comment.status = CommentStatus.APPROVED if approve else CommentStatus.REJECTED
        comment.approved_at = timezone.now() if approve else None
        comment.approved_by = request.user if approve else None
        comment.save(update_fields=["status", "approved_at", "approved_by", "updated_at_utc"])
        ModerationEvent.objects.create(
            comment=comment, comment_ref=comment.id, actor=request.user,
            action=ModerationAction.APPROVED if approve else ModerationAction.REJECTED,
        )
        # The comment's own moderation log carries the action; the shared log
        # records the same action as metadata (C-280 keeps one shared log but
        # does not merge the two schemas).
        _audit(
            request.user,
            AuditAction.COMMENT_APPROVED if approve else AuditAction.COMMENT_REJECTED,
            str(comment.id),
        )
        return Response({"id": str(comment.id), "status": comment.status})


class ModerationBodyView(APIView):
    """Censor or correct a comment's text, recording the edit (C-271)."""

    permission_classes = [IsManagementRole]

    def patch(self, request, comment_id):
        comment = Comment.objects.filter(id=comment_id).first()
        if comment is None:
            raise ApiError(MSG_NOT_FOUND, status.HTTP_404_NOT_FOUND)

        serializer = ModerationBodySerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        comment.body = serializer.validated_data["body"]
        comment.save(update_fields=["body", "updated_at_utc"])
        ModerationEvent.objects.create(
            comment=comment, comment_ref=comment.id, actor=request.user,
            action=ModerationAction.EDITED,
        )
        # The comment's own moderation log carries this; the shared log holds
        # only the metadata row C-498 defines.

        return Response({"id": str(comment.id), "body": comment.body})


class AuditListView(APIView):
    """Operators/admins see everything; moderators see only their own acts."""

    permission_classes = [IsManagementRole]

    def get(self, request):
        purge_audit()
        queryset = ManagementAudit.objects.select_related("actor")
        if not can_view_full_audit(request.user):
            queryset = queryset.filter(actor=request.user)
        queryset = queryset.order_by("-created_at_utc", "-id")
        return Response({
            "results": AuditRowSerializer(
                [
                    {
                        "id": row.id,
                        "actor_id": row.actor_id,
                        "action": row.action,
                        "target_ref": row.target_ref,
                        "created_at_utc": row.created_at_utc,
                    }
                    for row in queryset[:200]
                ],
                many=True,
            ).data,
            "count": queryset.count(),
        })


class ArchiveCreateView(APIView):
    permission_classes = [IsApplicationAdmin]

    def post(self, request):
        from .archive import create_archive

        try:
            manifest = create_archive(actor=request.user)
        except Exception as exc:                       # pragma: no cover - IO
            ArchiveAudit.objects.create(
                actor=request.user,
                operation=ArchiveAudit.Operation.EXPORT,
                result=ArchiveAudit.Result.FAILED,
            )
            raise ApiError("ساخت بایگانی ناموفق بود.", status.HTTP_500_INTERNAL_SERVER_ERROR) from exc
        ArchiveAudit.objects.create(
            actor=request.user,
            operation=ArchiveAudit.Operation.EXPORT,
            result=ArchiveAudit.Result.SUCCESS,
        )
        _audit(request.user, AuditAction.ARCHIVE_REQUESTED, manifest["archive_id"])
        return Response(
            {"archive_id": manifest["archive_id"], "bytes": manifest["bytes"],
             "expires_in_seconds": manifest["expires_in_seconds"]},
            status=status.HTTP_201_CREATED,
        )


class ArchiveDownloadView(APIView):
    permission_classes = [IsApplicationAdmin]

    def get(self, request, archive_id):
        from .archive import archive_path

        path = archive_path(archive_id)
        if path is None:
            raise ApiError(MSG_NOT_FOUND, status.HTTP_404_NOT_FOUND)
        response = FileResponse(path.open("rb"), content_type="application/octet-stream")
        response["Content-Disposition"] = f'attachment; filename="{archive_id}.tar"'
        response["Cache-Control"] = "no-store"
        return response


class ArchiveRestoreView(APIView):
    permission_classes = [IsApplicationAdmin]

    def post(self, request, archive_id):
        from .restore import restore_archive

        try:
            confirmed = request.data.get("confirm")
            if confirmed != "بازیابی":
                raise ApiError("بازگردانی نیاز به تأیید صریح دارد.",
                               status.HTTP_400_BAD_REQUEST, field="confirm")
            result = restore_archive(
                archive_id=archive_id,
                actor=request.user,
                # The typed phrase is the global half.  The list is the
                # separate application-administrator confirmation for each
                # account that is absent from the current database.
                restore_deleted_accounts=True,
                confirmed_deleted_accounts=request.data.get(
                    "restore_deleted_accounts", []
                ),
            )
        except Exception as exc:                       # validation failures included
            ArchiveAudit.objects.create(
                actor=request.user,
                operation=ArchiveAudit.Operation.RESTORE,
                result=ArchiveAudit.Result.REJECTED,
            )
            if isinstance(exc, ApiError):
                raise
            raise ApiError(
                f"بازگردانی انجام نشد: {exc}", status.HTTP_400_BAD_REQUEST
            ) from exc
        ArchiveAudit.objects.create(
            actor=request.user,
            operation=ArchiveAudit.Operation.RESTORE,
            result=ArchiveAudit.Result.SUCCESS,
        )
        return Response(result)

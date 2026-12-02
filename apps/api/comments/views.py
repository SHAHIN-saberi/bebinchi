"""Comment endpoints (§16.10).

    GET    /api/titles/{id}/comments/    session, approved only for others
    POST   /api/titles/{id}/comments/    session + opt-in, → pending
    PATCH  /api/comments/{id}/           author only, → pending again
    DELETE /api/comments/{id}/           author only

Reading requires a session (C-137 records `session` for the comment list);
the author sees their own pending/rejected rows with their status so they
know why nothing appeared, and everybody else sees only `approved`.

The list is newest-first in batches of 10 through the same opaque cursor as
recommendations, sorted by `(created_at_utc DESC, id DESC)`. The id tie-break
is not cosmetic: without it, two comments written in the same microsecond
could swap order between requests and a cursor would skip or duplicate one.

Rate limit: 10 submissions per rolling 24 h per account (C-233), 429 with the
generic body.
"""

from __future__ import annotations

import time

from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.api.accounts.permissions import IsAuthenticatedOptIn
from apps.api.common.errors import (
    MSG_BAD_CURSOR,
    MSG_CATALOG_UNAVAILABLE,
    MSG_RATE_LIMITED,
    ApiError,
)
from apps.api.common.pagination import decode_cursor, encode_cursor

from .models import (
    Comment,
    CommentStatus,
    ModerationAction,
    ModerationEvent,
)
from .serializers import CommentCreateSerializer, CommentSerializer

BATCH_SIZE = 10
SUBMIT_LIMIT = 10
SUBMIT_WINDOW = 24 * 3600


def _throttle_key(user_id: str) -> str:
    return f"comment:submit:{user_id}"


def _enforce_submit_limit(user_id: str) -> bool:
    now = time.monotonic()
    hits = [t for t in (cache.get(_throttle_key(user_id)) or []) if now - t < SUBMIT_WINDOW]
    if len(hits) >= SUBMIT_LIMIT:
        return False
    hits.append(now)
    cache.set(_throttle_key(user_id), hits, timeout=SUBMIT_WINDOW + 1)
    return True


def _scope_for(title_id: str, user_id: str) -> str:
    return f"comments:{title_id}:{user_id}"


class CommentCollectionView(APIView):
    """GET (list, any session) and POST (create, opt-in) on the same path.

    Permissions differ per method, which is why this is one class: splitting
    it into two URL entries would make one of them unreachable.
    """

    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAuthenticatedOptIn()]
        return [IsAuthenticated()]

    def get(self, request, title_id):
        scope = _scope_for(str(title_id), str(request.user.id))
        offset = 0
        raw_cursor = request.query_params.get("cursor")
        if raw_cursor:
            try:
                decoded_scope, offset = decode_cursor(raw_cursor)
            except Exception:
                raise ApiError(MSG_BAD_CURSOR, status.HTTP_400_BAD_REQUEST)
            if decoded_scope != scope or offset % BATCH_SIZE != 0:
                raise ApiError(MSG_BAD_CURSOR, status.HTTP_400_BAD_REQUEST)

        queryset = Comment.objects.filter(title_id=title_id).select_related("author")
        if not request.user.is_management:
            queryset = queryset.filter(
                Q(status=CommentStatus.APPROVED) | Q(author_id=request.user.id)
            )
        queryset = queryset.order_by("-created_at_utc", "-id")
        window = list(queryset[offset: offset + BATCH_SIZE + 1])
        has_more = len(window) > BATCH_SIZE
        window = window[:BATCH_SIZE]

        payload = CommentSerializer(
            window, many=True, context={"request": request}
        ).data
        return Response({
            "results": payload,
            "has_more": has_more,
            "next_cursor": encode_cursor(scope, offset + BATCH_SIZE) if has_more else None,
        })

    def post(self, request, title_id):
        if not _enforce_submit_limit(str(request.user.id)):
            return Response(
                {"detail": MSG_RATE_LIMITED},
                status=429,
                headers={"Retry-After": str(SUBMIT_WINDOW)},
            )

        serializer = CommentCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        from apps.api.catalog import repository

        try:
            exists = repository.get_title(str(title_id)) is not None
        except repository.GraphUnavailable:
            raise ApiError(MSG_CATALOG_UNAVAILABLE, status.HTTP_503_SERVICE_UNAVAILABLE)
        if not exists:
            raise ApiError("این اثر در کاتالوگ نیست.", status.HTTP_404_NOT_FOUND)

        already = Comment.objects.filter(
            title_id=title_id, author=request.user,
            status=CommentStatus.PENDING,
        ).exists()
        if already:
            raise ApiError(
                "برای این اثر یک نظر در انتظار تأیید داری.",
                status.HTTP_400_BAD_REQUEST, field="body",
            )

        with transaction.atomic():
            comment = Comment.objects.create(
                title_id=title_id,
                author=request.user,
                body=serializer.validated_data["body"],
                contains_spoiler=serializer.validated_data["contains_spoiler"],
            )
            ModerationEvent.objects.create(
                comment=comment, comment_ref=comment.id, actor=request.user,
                action=ModerationAction.SUBMITTED,
            )
        payload = CommentSerializer(comment, context={"request": request}).data
        return Response(payload, status=status.HTTP_201_CREATED)



class CommentDetailView(APIView):
    permission_classes = [IsAuthenticatedOptIn]

    def get_object(self, request, comment_id) -> Comment:
        comment = Comment.objects.filter(id=comment_id).select_related("author").first()
        if comment is None:
            raise ApiError("نظری با این شناسه نیست.", status.HTTP_404_NOT_FOUND)
        if comment.author_id != request.user.id and not request.user.is_management:
            raise ApiError("اجازه‌ی این کار را ندارید.", status.HTTP_403_FORBIDDEN)
        return comment

    def patch(self, request, comment_id):
        from .serializers import CommentEditSerializer

        comment = self.get_object(request, comment_id)
        if comment.author_id != request.user.id:
            raise ApiError("فقط نویسنده می‌تواند نظر را ویرایش کند.",
                           status.HTTP_403_FORBIDDEN)

        serializer = CommentEditSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            comment.body = serializer.validated_data["body"]
            if "contains_spoiler" in serializer.validated_data:
                comment.contains_spoiler = serializer.validated_data["contains_spoiler"]
            # An edited comment goes back to the queue: approval was for the
            # text that was read, not for whatever replaces it (C-271).
            comment.status = CommentStatus.PENDING
            comment.approved_at = None
            comment.approved_by = None
            comment.save()
            ModerationEvent.objects.create(
                comment=comment, comment_ref=comment.id, actor=request.user,
                action=ModerationAction.RESUBMITTED,
            )
        payload = CommentSerializer(comment, context={"request": request}).data
        return Response(payload)

    def delete(self, request, comment_id):
        comment = self.get_object(request, comment_id)
        if comment.author_id != request.user.id:
            raise ApiError("فقط نویسنده می‌تواند نظر را حذف کند.",
                           status.HTTP_403_FORBIDDEN)
        with transaction.atomic():
            ModerationEvent.objects.create(
                comment_ref=comment.id, actor=request.user,
                action=ModerationAction.DELETED_BY_AUTHOR,
            )
            comment.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

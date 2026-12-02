"""Event and rating endpoints (§16.10).

    POST /api/interactions/events/   204, batch of 1–20, all-or-nothing
    POST /api/ratings/               201 `{id, value, created_at_utc}`

Both require a session **and** personalization consent (C-137/C-138). A
rejected event is not partially stored, and the endpoint never creates a
rating or a derived event as a side effect.
"""

from __future__ import annotations

from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.api.accounts.permissions import IsAuthenticatedOptIn
from apps.api.common.errors import MSG_MAINTENANCE, ApiError

from . import graph
from .serializers import EventBatchSerializer, RatingSerializer, flatten_item_errors


class EventBatchView(APIView):
    permission_classes = [IsAuthenticatedOptIn]

    def post(self, request):
        serializer = EventBatchSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                flatten_item_errors(serializer.errors),
                status=status.HTTP_400_BAD_REQUEST,
            )

        payloads = [
            graph.EventPayload(
                event_type=item["event_type"],
                title_id=str(item["title_id"]),
                created_at_utc=item["created_at_utc"],
                local_date=item["local_date"].isoformat(),
                local_time=item["local_time"],
                utc_offset_minutes=item["utc_offset_minutes"],
                exposure_id=str(item["exposure_id"]) if item.get("exposure_id") else None,
                list_position=item.get("list_position"),
                session_id=item.get("session_id"),
                surface=item.get("surface"),
            )
            for item in serializer.validated_data["events"]
        ]

        graph.ensure_user_node(str(request.user.id), request.user.role)
        try:
            graph.write_events(str(request.user.id), payloads)
        except graph.GraphWriteError as exc:
            return Response({exc.field: [exc.detail]},
                            status=status.HTTP_400_BAD_REQUEST)
        except graph.GraphUnavailable:
            raise ApiError(MSG_MAINTENANCE, status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(status=status.HTTP_204_NO_CONTENT)


class RatingView(APIView):
    permission_classes = [IsAuthenticatedOptIn]

    def post(self, request):
        serializer = RatingSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        now = timezone.now()
        local = request.data.get("local") or {}
        local_date = local.get("date") or now.date().isoformat()
        local_time = local.get("time") or now.strftime("%H:%M")
        offset = local.get("utc_offset_minutes", 0)
        if offset % 15 != 0 or not -720 <= offset <= 840:
            offset = 0

        graph.ensure_user_node(str(request.user.id), request.user.role)
        try:
            created = graph.write_rating(
                user_id=str(request.user.id),
                title_id=str(serializer.validated_data["title_id"]),
                value=serializer.validated_data["value"],
                created_at_utc=now,
                local_date=str(local_date),
                local_time=str(local_time),
                utc_offset_minutes=int(offset),
            )
        except graph.GraphWriteError as exc:
            return Response({exc.field: [exc.detail]},
                            status=status.HTTP_400_BAD_REQUEST)
        except graph.GraphUnavailable:
            raise ApiError(MSG_MAINTENANCE, status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(created, status=status.HTTP_201_CREATED)

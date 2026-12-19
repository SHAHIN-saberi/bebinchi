"""Auth, profile, photo and account-deletion views (§16.9, §16.10).

Route map (C-137 + §16.10):

    POST   /api/auth/register/
    POST   /api/auth/login/
    POST   /api/auth/logout/
    GET    /api/auth/me/
    PATCH  /api/auth/me/
    DELETE /api/auth/me/
    POST   /api/auth/me/photo/
    DELETE /api/auth/me/photo/
    GET    /api/profile/photo/

The login endpoint implements the approved rolling throttle with a fixed
15-minute block, and returns the same generic failure body for an unknown
email and a wrong password (C-430).
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from pathlib import Path

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.api.common.errors import (
    MSG_EMAIL_TAKEN,
    MSG_LOGIN_FAILED,
    ApiError,
    error_response,
)
from apps.api.common.views import client_ip

from . import throttles
from .models import (
    AccountDeletionAudit,
    ProfilePhoto,
    User,
    email_throttle_key,
    normalise_email,
)
from .serializers import (
    ALLOWED_PHOTO_EXTENSIONS,
    ALLOWED_PHOTO_TYPES,
    LoginSerializer,
    PhotoSerializer,
    RegisterSerializer,
    UserSerializer,
    sniff_image_type,
)

logger = logging.getLogger("bbchi")


def _profile_payload(user: User) -> dict:
    return UserSerializer(user).data


class RegisterView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def post(self, request):
        ip = client_ip(request)
        scopes = [f"ip:{ip}"]
        try:
            throttles.check_blocked(
                "register", scopes, settings.THROTTLE_REGISTER_PER_IP
            )
        except throttles.Throttled as exc:
            return exc.as_response(Response)

        serializer = RegisterSerializer(data=request.data)
        if not serializer.is_valid():
            # C-429: malformed/invalid requests still count toward the limit.
            throttles.register_failure(
                "register", scopes, settings.THROTTLE_REGISTER_PER_IP,
                settings.THROTTLE_REGISTER_WINDOW_SECONDS,
            )
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        user = serializer.save()
        throttles.clear("register", scopes)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        request.session.cycle_key()
        request.session["_bbchi_session_created_at"] = timezone.now().isoformat()
        return Response(_profile_payload(user), status=status.HTTP_201_CREATED)


class LoginView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def post(self, request):
        ip = client_ip(request)
        serializer = LoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email_key = email_throttle_key(serializer.validated_data["email"])
        scopes = throttles.login_scopes(email_key, ip)
        login_limits = {
            "email": settings.THROTTLE_LOGIN_PER_EMAIL,
            "ip": settings.THROTTLE_LOGIN_PER_IP,
        }
        try:
            throttles.check_blocked(
                "login", scopes, settings.THROTTLE_LOGIN_PER_EMAIL, login_limits
            )
        except throttles.Throttled as exc:
            return exc.as_response(Response)

        # `UserManager.get_by_natural_key` normalises, and normalisation is
        # lowercase-then-NFC, so a case-only variant finds the same account
        # (C-264/C-433). C-430's generic failure is unchanged by this.
        user = authenticate(
            request,
            username=normalise_email(serializer.validated_data["email"]),
            password=serializer.validated_data["password"],
        )
        if user is None:
            # Unknown email and wrong password are indistinguishable (C-430).
            throttles.register_failure(
                "login", scopes, settings.THROTTLE_LOGIN_PER_EMAIL,
                settings.THROTTLE_WINDOW_SECONDS, login_limits,
            )
            return error_response(MSG_LOGIN_FAILED, status.HTTP_400_BAD_REQUEST)

        throttles.clear("login", scopes)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        request.session.cycle_key()
        request.session["_bbchi_session_created_at"] = timezone.now().isoformat()
        return Response(_profile_payload(user), status=status.HTTP_200_OK)


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(_profile_payload(request.user))

    def patch(self, request):
        serializer = UserSerializer(request.user, data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response(_profile_payload(request.user))

    def delete(self, request):
        from .anonymize import delete_account

        mode = delete_account(request.user)
        logout(request)
        logger.info("account_deleted mode=%s", mode)
        return Response(status=status.HTTP_204_NO_CONTENT)


def _validate_photo_upload(upload) -> str | None:
    """Signature + extension + declared type agreement (§16.9 C-198)."""
    if upload.size > settings.PHOTO_MAX_BYTES:
        return "حجم عکس حداکثر ۲ مگابایت است."
    declared = (upload.content_type or "").lower()
    if declared not in ALLOWED_PHOTO_TYPES:
        return "فقط عکس JPEG یا PNG مجاز است."
    name = (upload.name or "").lower()
    extension = name[name.rfind("."):] if "." in name else ""
    if extension not in ALLOWED_PHOTO_EXTENSIONS:
        return "پسوند فایل باید jpg، jpeg یا png باشد."
    head = upload.read(8)
    upload.seek(0)
    sniffed = sniff_image_type(head)
    if sniffed is None or sniffed != declared:
        return "فایل عکس معتبر نیست."
    return None


class MyPhotoView(APIView):
    """Upload/replace and remove the owner's photo (C-171, C-196–C-201).

    The stored name is a random UUID plus the sniffed extension, so no photo
    path is predictable and no user-supplied filename reaches the filesystem.
    The previous file is deleted before the new row is written, because C-201
    requires immediate removal of the replaced file from the active volume.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        upload = request.FILES.get("image")
        if upload is None:
            return Response({"image": ["فایل عکس ارسال نشد."]},
                            status=status.HTTP_400_BAD_REQUEST)
        problem = _validate_photo_upload(upload)
        if problem:
            return Response({"image": [problem]}, status=status.HTTP_400_BAD_REQUEST)

        mime = sniff_image_type(upload.read(8))
        upload.seek(0)
        digest = hashlib.sha256()
        for chunk in upload.chunks():
            digest.update(chunk)
        upload.seek(0)

        extension = {"image/jpeg": "jpg", "image/png": "png"}[mime]
        relative = f"photos/{uuid.uuid4().hex}.{extension}"
        absolute = Path(settings.MEDIA_ROOT) / relative
        absolute.parent.mkdir(parents=True, exist_ok=True)
        with absolute.open("wb") as handle:
            for chunk in upload.chunks():
                handle.write(chunk)

        with transaction.atomic():
            existing = ProfilePhoto.objects.filter(user=request.user).first()
            if existing is not None:
                existing.absolute_path.unlink(missing_ok=True)
                existing.delete()
            photo = ProfilePhoto.objects.create(
                user=request.user,
                path=relative,
                sha256=digest.hexdigest(),
                bytes=absolute.stat().st_size,
                content_type=mime,
            )
        return Response(PhotoSerializer(photo).data, status=status.HTTP_201_CREATED)

    def delete(self, request):
        photo = ProfilePhoto.objects.filter(user=request.user).first()
        if photo is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        photo.absolute_path.unlink(missing_ok=True)
        photo.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MyPhotoRawView(APIView):
    """Owner-only raw bytes with the safety headers (§16.9 C-459, C-198)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.http import FileResponse

        photo = ProfilePhoto.objects.filter(user=request.user).first()
        if photo is None:
            raise ApiError("عکسی ثبت نشده است.", status.HTTP_404_NOT_FOUND)
        response = FileResponse(photo.absolute_path.open("rb"),
                                content_type=photo.content_type)
        response["Content-Disposition"] = 'inline; filename="photo"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response

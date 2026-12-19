"""Account deletion and the approved random-key retention contract (§16.9).

SQLite is authoritative for identity.  Approved comments survive deletion only
when the local-only retention assessment allows it; they have no author FK and
use the approved generic attribution.  Graph history is re-keyed in one Neo4j
transaction when a graph mirror is available.  A missing local graph is a
no-op for SQLite-only development, while a reachable graph that fails must not
be silently treated as successfully anonymised.
"""

from __future__ import annotations

import logging
import uuid

from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone

from .models import AccountDeletionAudit, ProfilePhoto, User

logger = logging.getLogger("bbchi")

# This must be backed by docs/privacy-assessment.md.  Changing the deployment
# boundary requires changing both the written assessment and this gate.
LOCAL_ONLY_BOUNDARY = True


def _purge_sessions(user: User) -> None:
    for session in Session.objects.filter(expire_date__gte=timezone.now()):
        data = session.get_decoded()
        if data.get("_auth_user_id") == str(user.pk):
            session.delete()


def _delete_photo(user: User) -> None:
    photo = ProfilePhoto.objects.filter(user=user).first()
    if photo is None:
        return
    photo.absolute_path.unlink(missing_ok=True)
    photo.delete()


def _graph_anonymise(user_id, pseudonym: str, retain: bool) -> bool:
    """Return ``False`` only when an available graph operation failed.

    ``None`` from the driver means there is no graph mirror in this local
    SQLite-only run.  It is safe to perform the local deletion without
    pretending that a graph re-key happened; the log records that distinction.
    """
    from apps.api.common import neo4j
    from apps.api.interactions import graph

    if neo4j.get_driver() is None:
        logger.info("account_graph_mirror_absent user=%s", user_id)
        return True
    try:
        graph.anonymize_user(str(user_id), pseudonym, retain=retain)
        return True
    except graph.GraphUnavailable:
        logger.exception("account_graph_anonymisation_failed user=%s", user_id)
        return False


def delete_account(user: User) -> str:
    """Delete the account and return the audit mode actually applied."""
    pseudonym = uuid.uuid4().hex
    retain = bool(
        LOCAL_ONLY_BOUNDARY
        and getattr(settings, "BBCHI_ALLOW_RETENTION", False)
    )

    # The graph transaction cannot be rolled back by Django.  If it fails,
    # choose the fail-closed purge branch before erasing the SQLite identity.
    if retain and not _graph_anonymise(user.id, pseudonym, True):
        retain = False
    if not retain:
        _graph_anonymise(user.id, pseudonym, False)

    with transaction.atomic():
        _purge_sessions(user)
        _delete_photo(user)

        from apps.api.comments.models import Comment, CommentStatus

        if retain:
            # Only approved text is retained.  Pending/rejected text is removed
            # with the account; metadata-only moderation events remain.
            Comment.objects.filter(
                author=user, status=CommentStatus.APPROVED,
            ).update(author=None, author_anonymized_key=pseudonym)
            Comment.objects.filter(author=user).exclude(
                status=CommentStatus.APPROVED,
            ).delete()
        else:
            Comment.objects.filter(author=user).delete()

        mode = (
            AccountDeletionAudit.Mode.ANONYMISED if retain
            else AccountDeletionAudit.Mode.PURGED
        )
        audit = AccountDeletionAudit.objects.create(
            subject_ref=pseudonym, mode=mode,
        )

        # Remove identity before deleting the row; all other FKs use SET_NULL
        # or the explicit comment handling above, never a cascading body delete.
        user.email = f"deleted-{pseudonym}@invalid"
        user.display_name = None
        user.age_years = None
        user.personalization_opt_in = False
        user.personalization_consent_at = None
        user.is_active = False
        user.set_unusable_password()
        user.save()
        _handle_audit_rows(user, retain=retain)
        user.delete()
        audit.completed_at = timezone.now()
        audit.save(update_fields=["completed_at"])
    return mode


def _handle_audit_rows(user, retain: bool | None = None) -> None:
    """C-498: audit rows follow the same retention decision as the history."""
    from apps.api.management.models import anonymise_actor_rows, delete_actor_rows

    if retain is None:
        retain = bool(
            LOCAL_ONLY_BOUNDARY
            and getattr(settings, "BBCHI_ALLOW_RETENTION", False)
        )
    if retain:
        anonymise_actor_rows(user.id, f"deleted-{uuid.uuid4().hex}")
    else:
        delete_actor_rows(user.id)

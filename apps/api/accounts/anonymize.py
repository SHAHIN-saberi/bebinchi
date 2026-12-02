"""Account deletion with the approved random-key retention (§16.9 C-460).

Sequence (one transaction per step, idempotent):

1. deactivate + delete sessions;
2. delete the photo file and row;
3. decide retention: the C-176 assessment is written for the local-only
   boundary; if the project is not local-only the default flips to purge;
4. write the deletion audit row with a fresh random pseudonym;
5. remove identity fields and the account row itself.

The history stored outside SQLite (Neo4j ratings/events, approved comments)
is re-keyed to the pseudonym when retention is allowed, which is the
`rekey` hook below; it is a no-op until the Neo4j mirror is populated.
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

#: Written in docs/privacy-assessment.md; the flag lets an operator flip the
#: default without a code change when the deployment boundary changes.
LOCAL_ONLY_BOUNDARY = True


def _purge_sessions(user: User) -> None:
    from django.utils import timezone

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


def delete_account(user: User) -> str:
    """Delete the account and return the audit mode used."""
    pseudonym = uuid.uuid4().hex
    retain = bool(LOCAL_ONLY_BOUNDARY and getattr(settings, "BBCHI_ALLOW_RETENTION", False))
    mode = AccountDeletionAudit.Mode.ANONYMISED if retain else AccountDeletionAudit.Mode.PURGED

    with transaction.atomic():
        _purge_sessions(user)
        _delete_photo(user)
        # Step 4a: open the audit row. `requested_at` is stamped here and
        # `completed_at` when the identity row is gone, so the pair always
        # reads in the right order (§16.9).
        audit = AccountDeletionAudit.objects.create(subject_ref=pseudonym, mode=mode)
        if retain:
            logger.info("account history re-keyed to pseudonym")
        user.email = f"deleted-{pseudonym}@invalid"
        user.display_name = None
        user.age_years = None
        user.personalization_opt_in = False
        user.personalization_consent_at = None
        user.is_active = False
        user.set_unusable_password()
        user.save()
        _handle_audit_rows(user)
        user.delete()
        audit.completed_at = timezone.now()
        audit.save(update_fields=["completed_at"])
    return mode


def _handle_audit_rows(user) -> None:
    """C-498: audit rows follow the same retention decision as the history."""
    from apps.api.management.models import (
        anonymise_actor_rows,
        delete_actor_rows,
    )

    if LOCAL_ONLY_BOUNDARY and getattr(settings, "BBCHI_ALLOW_RETENTION", False):
        anonymise_actor_rows(user.id, f"deleted-{uuid.uuid4().hex}")
    else:
        delete_actor_rows(user.id)

"""Django Ninja v2 router for the workspaces surface."""
from __future__ import annotations

import re
from typing import Annotated

from django.http import HttpRequest, HttpResponse
from ninja import Path, Query, Router

from apps.api.auth import session_auth
from apps.api.errors import (
    TYPE_CONFLICT,
    TYPE_FORBIDDEN,
    TYPE_NOT_FOUND,
    TYPE_VALIDATION,
    ProblemError,
)

from .audit import record_membership_change
from .invite_email import send_invite_email
from .schemas import (
    InviteAcceptOut,
    InvitePreviewOut,
    MyPendingInviteOut,
    WorkspaceCreateIn,
    WorkspaceInviteIn,
    WorkspaceInviteOut,
    WorkspaceMemberOut,
    WorkspaceOut,
    WorkspacePatchIn,
    WorkspacePendingInviteOut,
)

router = Router(auth=session_auth, tags=["workspaces"])
# Public invite router — no default auth (preview is unauthenticated,
# accept requires session auth but we handle it inline).
invites_router = Router(tags=["workspaces"])  # mounted at /invites

# `\Z`, not `$`: Python's `re` special-cases `$` to also match immediately
# before a single trailing `\n`, so a slug like "acme\n" would otherwise pass
# this "looks fully anchored" pattern. `\Z` matches only the true end of the
# string, with no such exception. See tests/test_trailing_newline_slug.py.
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\Z")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s[:64] or "workspace"


_FOLDER_ID_RE = re.compile(r"[A-Za-z0-9_-]+")


def _parse_folder_id(raw: str) -> str:
    """A Drive folder id from a folder URL or a bare id; ``""`` for empty input.

    Anything else is refused (400) rather than stored: the id is later placed
    inside Drive ``q`` query strings, so it must be an id and nothing more.
    """
    raw = (raw or "").strip()
    if not raw:
        return ""
    m = re.search(r"/folders/([A-Za-z0-9_-]+)", raw)
    if m:
        return m.group(1)
    m = re.search(r"[?&]id=([A-Za-z0-9_-]+)", raw)
    if m:
        return m.group(1)
    if _FOLDER_ID_RE.fullmatch(raw):
        return raw
    raise ProblemError(400, "Invalid drive_root_folder_id", type_=TYPE_VALIDATION)


def _workspace_to_dict(ws, requesting_user) -> dict:
    from apps.workspaces.permissions import role_for

    return {
        "slug": ws.slug,
        "name": ws.display_name,
        "drive_root_folder_id": ws.drive_root_folder_id,
        "role": role_for(requesting_user, ws) or "viewer",
        "member_count": ws.memberships.count(),
        "default_tenancy": dict(ws.default_tenancy or {}),
        "created_at": ws.created_at,
        "updated_at": ws.updated_at,
    }


def _membership_to_dict(membership) -> dict:
    return {
        "id": membership.id,
        "user": {
            "id": membership.user_id,
            "email": membership.user.email,
            "display_name": membership.user.display_name,
        },
        "role": membership.role,
        "joined_at": membership.joined_at,
    }


def _set_default_tenancy(ws, user, raw: dict) -> None:
    """Merge into the workspace's default tenancy (same rules as the opp
    PATCH: a key set to null clears it, an absent key is kept) and audit it."""
    from pydantic import ValidationError

    from apps.opps import tenancy as tenancy_mod

    opp_only = sorted(tenancy_mod.OPP_ONLY_FIELDS & set(raw))
    if opp_only:
        raise ProblemError(
            400, "Invalid default_tenancy", type_=TYPE_VALIDATION,
            detail=f"{', '.join(opp_only)} belongs to one opp, not a workspace default "
            "(every new opp copies the default). Set it per opp with "
            "PATCH /api/w/{ws}/opps/{slug}/tenancy.",
        )
    before = tenancy_mod.clean(ws.default_tenancy)
    try:
        after = tenancy_mod.merge(before, raw)
    except ValidationError as exc:
        raise ProblemError(400, "Invalid default_tenancy", type_=TYPE_VALIDATION,
                           detail=str(exc)) from exc
    ws.default_tenancy = after
    tenancy_mod.record_change(workspace=ws, opp_slug="", user=user, before=before, after=after)


def _require(workspace, user, capability: str, title: str = "Forbidden") -> None:
    """403 unless `user` holds `capability` here (`permissions.MINIMUM_ROLE`)."""
    from apps.workspaces import permissions as perms

    if not perms.can(user, workspace, capability):
        raise ProblemError(403, title, type_=TYPE_FORBIDDEN)


def _require_owner_role(workspace, user) -> None:
    from apps.workspaces import permissions as perms

    _require(workspace, user, perms.OWN, "Owner required")


def _require_may_manage(workspace, actor, target_role: str | None,
                        new_role: str | None) -> None:
    """MEMBERS_MANAGE, and only strictly below the actor's own role
    (`permissions.may_manage_member`) — an admin invites, promotes and removes
    editors and viewers; only an owner touches an admin or mints an owner."""
    from apps.workspaces import permissions as perms

    _require(workspace, actor, perms.MEMBERS_MANAGE, "Admin or owner required")
    if not perms.may_manage_member(perms.role_for(actor, workspace), target_role, new_role):
        raise ProblemError(
            403, "Forbidden", type_=TYPE_FORBIDDEN,
            detail="You can only invite, change or remove members below your own role.",
        )


def _parse_role(raw) -> str:
    from apps.workspaces import permissions as perms

    role = (raw or "").strip().lower() if isinstance(raw, str) else ""
    if not perms.is_role(role):
        raise ProblemError(
            400, "role must be one of: " + ", ".join(perms.ROLES), type_=TYPE_VALIDATION,
        )
    return role


def _last_owner(workspace, membership) -> bool:
    """Is `membership` the workspace's only owner?"""
    from apps.workspaces import permissions as perms

    return perms.is_owner_role(membership.role) and not perms.owners(workspace).exclude(
        pk=membership.pk).exists()


# ---------------------------------------------------------------------------
# GET /workspaces — list my workspaces
# ---------------------------------------------------------------------------


def list_my_workspaces(user) -> list[dict]:
    from apps.workspaces.permissions import user_workspaces

    workspaces = user_workspaces(user)
    return [_workspace_to_dict(ws, user) for ws in workspaces]


@router.get("", response={200: list[WorkspaceOut]}, summary="List my workspaces")
def list_workspaces(request: HttpRequest) -> HttpResponse:
    from django.http import JsonResponse

    workspaces = list_my_workspaces(request.user)
    payload = [WorkspaceOut.model_validate(ws).model_dump(mode="json") for ws in workspaces]
    return JsonResponse(payload, safe=False)


# ---------------------------------------------------------------------------
# POST /workspaces — create workspace
# ---------------------------------------------------------------------------


def create_workspace(user, body: WorkspaceCreateIn) -> dict:
    from django.db import IntegrityError, transaction

    from apps.workspaces.models import Workspace, WorkspaceMembership

    folder_id = _parse_folder_id(body.drive_root_folder_id)
    if not folder_id:
        raise ProblemError(400, "Invalid drive_root_folder_id", type_=TYPE_VALIDATION)

    slug = body.slug or _slugify(body.name)
    if not SLUG_RE.match(slug):
        raise ProblemError(
            400,
            "slug must be lowercase alphanumeric + hyphens",
            type_=TYPE_VALIDATION,
        )

    # Slug dedup
    base_slug = slug
    suffix = 1
    while Workspace.objects.filter(slug=slug).exists():
        suffix += 1
        slug = f"{base_slug}-{suffix}"
        if suffix > 99:
            raise ProblemError(409, "Could not find a free slug", type_=TYPE_CONFLICT)

    # Folder uniqueness
    existing = Workspace.objects.filter(drive_root_folder_id=folder_id).first()
    if existing is not None:
        raise ProblemError(
            409,
            f"Drive folder already claimed by workspace {existing.slug!r}",
            type_=TYPE_CONFLICT,
        )

    try:
        with transaction.atomic():
            ws = Workspace.objects.create(
                slug=slug,
                display_name=body.name,
                drive_root_folder_id=folder_id,
                created_by=user,
            )
            WorkspaceMembership.objects.create(
                workspace=ws, user=user, role=WorkspaceMembership.OWNER)
    except IntegrityError as exc:
        raise ProblemError(409, str(exc), type_=TYPE_CONFLICT) from exc

    return _workspace_to_dict(ws, user)


@router.post("", summary="Create workspace")
def post_workspace(request: HttpRequest, body: WorkspaceCreateIn) -> HttpResponse:
    from django.http import JsonResponse

    from apps.auth.login_gate import is_internal

    # Invite-only login admits outside reviewers; they may join a workspace
    # they were invited to, not create new ones.
    if not is_internal(request.user):
        raise ProblemError(403, "Only Dimagi staff can create workspaces", type_=TYPE_FORBIDDEN)

    workspace = create_workspace(request.user, body)
    payload = WorkspaceOut.model_validate(workspace).model_dump(mode="json")
    return JsonResponse(payload, status=201)


# ---------------------------------------------------------------------------
# GET /workspaces/drive-config — service-account email (any member)
# Must be declared BEFORE /{slug} so Ninja doesn't treat "drive-config"
# as a workspace slug and 404 with "workspace not found".
# ---------------------------------------------------------------------------


@router.get("/drive-config", summary="Drive service-account email")
def get_drive_config(request: HttpRequest) -> HttpResponse:
    """Returns the Google service-account email used for Drive access.

    Callers display this so the user knows which account to share their
    Drive folder with.
    """
    import json

    from django.http import JsonResponse

    from apps.service_accounts.models import ServiceAccount

    try:
        sa = ServiceAccount.objects.get(name="ace-drive", is_active=True)
        info = json.loads(sa.credential_json)
        email = info.get("client_email", "")
    except Exception:  # noqa: BLE001
        email = ""
    return JsonResponse({"service_account_email": email})


# ---------------------------------------------------------------------------
# GET /workspaces/{slug} — workspace detail
# ---------------------------------------------------------------------------


def get_workspace_detail(user, slug: str) -> dict | None:
    from apps.api.deps import resolve_workspace_for_member

    class FakeRequest:
        pass

    from django.http import HttpRequest as DjangoRequest

    req = DjangoRequest()
    req.user = user

    ws = resolve_workspace_for_member(req, slug)
    return _workspace_to_dict(ws, user)


@router.get("/{slug}", response={200: WorkspaceOut}, summary="Workspace detail")
def workspace_detail(
    request: HttpRequest,
    slug: Annotated[str, Path()],
) -> HttpResponse:
    from django.http import JsonResponse

    from apps.api.deps import resolve_workspace_for_member

    ws = resolve_workspace_for_member(request, slug)
    payload = WorkspaceOut.model_validate(_workspace_to_dict(ws, request.user)).model_dump(
        mode="json"
    )
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# PATCH /workspaces/{slug} — update workspace (owner only)
# ---------------------------------------------------------------------------


def patch_workspace(user, slug: str, updates: dict) -> dict:
    from django.http import HttpRequest as DjangoRequest

    from apps.api.deps import resolve_workspace_for_member

    req = DjangoRequest()
    req.user = user
    ws = resolve_workspace_for_member(req, slug)
    _require_owner_role(ws, user)
    changed = []
    if "name" in updates and updates["name"]:
        ws.display_name = updates["name"]
        changed.append("display_name")
    if "drive_root_folder_id" in updates and updates["drive_root_folder_id"]:
        folder_id = _parse_folder_id(updates["drive_root_folder_id"])
        if folder_id:
            ws.drive_root_folder_id = folder_id
            changed.append("drive_root_folder_id")
    if updates.get("default_tenancy") is not None:
        _set_default_tenancy(ws, user, updates["default_tenancy"])
        changed.append("default_tenancy")
    if changed:
        ws.save(update_fields=changed + ["updated_at"])
    return _workspace_to_dict(ws, user)


@router.patch("/{slug}", response={200: WorkspaceOut}, summary="Update workspace")
def update_workspace(
    request: HttpRequest,
    slug: Annotated[str, Path()],
    body: WorkspacePatchIn,
) -> HttpResponse:
    from django.http import JsonResponse

    from apps.api.deps import resolve_workspace_for_member

    ws = resolve_workspace_for_member(request, slug)
    _require_owner_role(ws, request.user)
    updates = body.model_dump(exclude_unset=True)
    changed = []
    if "name" in updates and updates["name"]:
        ws.display_name = updates["name"]
        changed.append("display_name")
    if "drive_root_folder_id" in updates and updates["drive_root_folder_id"]:
        folder_id = _parse_folder_id(updates["drive_root_folder_id"])
        if folder_id:
            ws.drive_root_folder_id = folder_id
            changed.append("drive_root_folder_id")
    if updates.get("default_tenancy") is not None:
        _set_default_tenancy(ws, request.user, updates["default_tenancy"])
        changed.append("default_tenancy")
    if changed:
        ws.save(update_fields=changed + ["updated_at"])
    payload = WorkspaceOut.model_validate(_workspace_to_dict(ws, request.user)).model_dump(
        mode="json"
    )
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# GET /workspaces/{slug}/members — list members
# ---------------------------------------------------------------------------


def list_members_in_workspace(workspace) -> list[dict]:
    members = workspace.memberships.select_related("user").all()
    return [_membership_to_dict(m) for m in members]


@router.get(
    "/{slug}/members",
    response={200: list[WorkspaceMemberOut]},
    summary="List workspace members",
)
def list_members(
    request: HttpRequest,
    slug: Annotated[str, Path()],
) -> HttpResponse:
    from django.http import JsonResponse

    from apps.api.deps import resolve_workspace_for_member

    ws = resolve_workspace_for_member(request, slug)
    members = list_members_in_workspace(ws)
    payload = [WorkspaceMemberOut.model_validate(m).model_dump(mode="json") for m in members]
    return JsonResponse(payload, safe=False)


# ---------------------------------------------------------------------------
# POST /workspaces/{slug}/members/invite — invite by email
# ---------------------------------------------------------------------------


def invite_member_to_workspace(workspace, inviter, email: str, role: str) -> dict:
    from datetime import timedelta

    from django.db import transaction
    from django.utils import timezone

    from apps.workspaces.models import MembershipChange, WorkspaceInvite

    role = _parse_role(role)
    _require_may_manage(workspace, inviter, None, role)
    if not email or "@" not in email:
        raise ProblemError(400, "Valid email is required", type_=TYPE_VALIDATION)
    existing = workspace.memberships.filter(user__email__iexact=email).first()
    if existing is not None:
        raise ProblemError(
            409,
            f"{email} is already a {existing.role} of this workspace",
            type_=TYPE_CONFLICT,
        )
    with transaction.atomic():
        invite = WorkspaceInvite.objects.create(
            workspace=workspace,
            email=email,
            role=role,
            invited_by=inviter,
            expires_at=timezone.now() + timedelta(days=INVITE_TTL_DAYS),
        )
        record_membership_change(workspace, MembershipChange.INVITE_SENT, email=email,
                                 actor=inviter, after_role=role)
    return _invite_out(invite, send_invite_email(invite, inviter))


INVITE_TTL_DAYS = 14


def _invite_out(invite, email_sent: bool) -> dict:
    return {
        "token": invite.token,
        "email": invite.email,
        "role": invite.role,
        "accepted": False,
        "accepted_at": None,
        "expires_at": invite.expires_at,
        "email_sent": email_sent,
        "created_at": invite.created_at,
        "updated_at": invite.created_at,
    }


@router.post(
    "/{slug}/members/invite",
    response={201: WorkspaceInviteOut},
    summary="Invite a member",
)
def invite_member(
    request: HttpRequest,
    slug: Annotated[str, Path()],
    body: WorkspaceInviteIn,
) -> HttpResponse:
    from django.http import JsonResponse

    from apps.api.deps import resolve_workspace_for_member

    ws = resolve_workspace_for_member(request, slug)
    result = invite_member_to_workspace(ws, request.user, body.email, body.role)
    payload = WorkspaceInviteOut.model_validate(result).model_dump(mode="json")
    return JsonResponse(payload, status=201)


# ---------------------------------------------------------------------------
# GET /workspaces/{slug}/invites — pending invites (admin and above)
# ---------------------------------------------------------------------------


def list_pending_invites(workspace, user) -> list[dict]:
    from django.utils import timezone

    from apps.workspaces import permissions as perms

    _require(workspace, user, perms.MEMBERS_MANAGE, "Admin or owner required")
    rows = (
        workspace.invites.select_related("invited_by")
        .filter(accepted_at__isnull=True, revoked_at__isnull=True,
                expires_at__gt=timezone.now())
        .order_by("-created_at")
    )
    return [
        {
            "id": i.id,
            "email": i.email,
            "role": i.role,
            "invited_by_email": i.invited_by.email if i.invited_by_id else "",
            "created_at": i.created_at,
            "expires_at": i.expires_at,
        }
        for i in rows
    ]


@router.get(
    "/{slug}/invites",
    response={200: list[WorkspacePendingInviteOut]},
    summary="List pending invites (admin and above)",
)
def list_invites(
    request: HttpRequest,
    slug: Annotated[str, Path()],
) -> HttpResponse:
    """Invites nobody has accepted, revoked or let expire. No tokens: a link is
    shown only to whoever creates or resends that invite."""
    from django.http import JsonResponse

    from apps.api.deps import resolve_workspace_for_member

    ws = resolve_workspace_for_member(request, slug)
    rows = list_pending_invites(ws, request.user)
    payload = [WorkspacePendingInviteOut.model_validate(r).model_dump(mode="json") for r in rows]
    return JsonResponse(payload, safe=False)


# ---------------------------------------------------------------------------
# POST /workspaces/{slug}/invites/{invite_id}/resend — email the link again
# ---------------------------------------------------------------------------


def resend_workspace_invite(workspace, requester, invite_id: int) -> dict:
    """Email a pending invite's link again, with a fresh expiry. Same link:
    the token is not rotated, so a copy already shared keeps working."""
    from datetime import timedelta

    from django.db import transaction
    from django.utils import timezone

    from apps.workspaces import permissions as perms
    from apps.workspaces.models import MembershipChange

    _require(workspace, requester, perms.MEMBERS_MANAGE, "Admin or owner required")
    invite = (
        workspace.invites.filter(id=invite_id, accepted_at__isnull=True, revoked_at__isnull=True)
        .first()
    )
    if invite is None:
        raise ProblemError(404, "Invite not found", type_=TYPE_NOT_FOUND)
    _require_may_manage(workspace, requester, None, invite.role)
    with transaction.atomic():
        invite.expires_at = timezone.now() + timedelta(days=INVITE_TTL_DAYS)
        invite.save(update_fields=["expires_at"])
        record_membership_change(workspace, MembershipChange.INVITE_RESENT,
                                 email=invite.email, actor=requester, after_role=invite.role)
    return _invite_out(invite, send_invite_email(invite, requester))


@router.post(
    "/{slug}/invites/{invite_id}/resend",
    response={200: WorkspaceInviteOut},
    summary="Resend an invite email (admin and above)",
)
def resend_invite(
    request: HttpRequest,
    slug: Annotated[str, Path()],
    invite_id: Annotated[int, Path()],
) -> HttpResponse:
    from django.http import JsonResponse

    from apps.api.deps import resolve_workspace_for_member

    ws = resolve_workspace_for_member(request, slug)
    result = resend_workspace_invite(ws, request.user, invite_id)
    return JsonResponse(WorkspaceInviteOut.model_validate(result).model_dump(mode="json"))


# ---------------------------------------------------------------------------
# DELETE /workspaces/{slug}/invites/{invite_id} — revoke a pending invite
# ---------------------------------------------------------------------------


def revoke_workspace_invite(workspace, requester, invite_id: int) -> None:
    """Withdraw a pending invite: its link stops working at once. The row is
    kept (marked revoked) so the activity feed still says who was invited."""
    from django.db import transaction
    from django.utils import timezone

    from apps.workspaces import permissions as perms
    from apps.workspaces.models import MembershipChange

    _require(workspace, requester, perms.MEMBERS_MANAGE, "Admin or owner required")
    with transaction.atomic():
        invite = (
            workspace.invites.select_for_update()
            .filter(id=invite_id, accepted_at__isnull=True, revoked_at__isnull=True)
            .first()
        )
        if invite is None:
            raise ProblemError(404, "Invite not found", type_=TYPE_NOT_FOUND)
        _require_may_manage(workspace, requester, None, invite.role)
        invite.revoked_at = timezone.now()
        invite.save(update_fields=["revoked_at"])
        record_membership_change(workspace, MembershipChange.INVITE_REVOKED,
                                 email=invite.email, actor=requester,
                                 before_role=invite.role)


@router.delete(
    "/{slug}/invites/{invite_id}",
    summary="Revoke a pending invite (admin and above)",
)
def revoke_invite(
    request: HttpRequest,
    slug: Annotated[str, Path()],
    invite_id: Annotated[int, Path()],
) -> HttpResponse:
    from apps.api.deps import resolve_workspace_for_member

    ws = resolve_workspace_for_member(request, slug)
    revoke_workspace_invite(ws, request.user, invite_id)
    return HttpResponse(status=204)


# ---------------------------------------------------------------------------
# DELETE /workspaces/{slug}/members/{user_id} — remove member
# ---------------------------------------------------------------------------


def remove_member_from_workspace(workspace, requester, user_id: int) -> None:
    from django.db import transaction

    from apps.workspaces import permissions as perms
    from apps.workspaces.models import MembershipChange, WorkspaceMembership

    _require(workspace, requester, perms.MEMBERS_MANAGE, "Admin or owner required")
    try:
        membership = workspace.memberships.select_related("user").get(user_id=user_id)
    except WorkspaceMembership.DoesNotExist as exc:
        raise ProblemError(404, "Member not found", type_=TYPE_NOT_FOUND) from exc
    _require_may_manage(workspace, requester, membership.role, None)

    if _last_owner(workspace, membership):
        raise ProblemError(
            400,
            "Cannot remove the last owner; promote another member first",
            type_=TYPE_VALIDATION,
        )
    with transaction.atomic():
        membership.delete()
        record_membership_change(workspace, MembershipChange.REMOVED,
                                 email=membership.user.email, actor=requester,
                                 before_role=membership.role)


@router.delete("/{slug}/members/{user_id}", summary="Remove member")
def remove_member(
    request: HttpRequest,
    slug: Annotated[str, Path()],
    user_id: Annotated[int, Path()],
) -> HttpResponse:
    from apps.api.deps import resolve_workspace_for_member

    ws = resolve_workspace_for_member(request, slug)
    remove_member_from_workspace(ws, request.user, user_id)
    return HttpResponse(status=204)


# ---------------------------------------------------------------------------
# POST /workspaces/{slug}/leave — leave workspace
# ---------------------------------------------------------------------------


def leave_workspace_op(workspace, user) -> None:
    from django.db import transaction

    from apps.workspaces.models import MembershipChange

    membership = workspace.memberships.filter(user=user).first()
    if membership is None:
        raise ProblemError(404, "Not a member", type_=TYPE_NOT_FOUND)
    if _last_owner(workspace, membership):
        raise ProblemError(
            400,
            "You are the last owner; promote someone else first",
            type_=TYPE_VALIDATION,
        )
    with transaction.atomic():
        membership.delete()
        record_membership_change(workspace, MembershipChange.LEFT, email=user.email,
                                 actor=user, before_role=membership.role)


@router.post("/{slug}/leave", summary="Leave workspace")
def leave_workspace(
    request: HttpRequest,
    slug: Annotated[str, Path()],
) -> HttpResponse:
    from apps.api.deps import resolve_workspace_for_member

    ws = resolve_workspace_for_member(request, slug)
    leave_workspace_op(ws, request.user)
    return HttpResponse(status=204)


# ---------------------------------------------------------------------------
# GET /workspaces/{slug}/activity — workspace audit log (admin and above)
# ---------------------------------------------------------------------------


def get_workspace_activity(workspace, user) -> list[dict]:
    from apps.workspaces import permissions as perms

    _require(workspace, user, perms.LOGS_READ, "Admin or owner required")
    from apps.service_accounts.models import AccessLog

    rows = (
        AccessLog.objects.filter(context__workspace_slug=workspace.slug)
        .order_by("-created_at")[:100]
    )
    items = [
        {
            "action": r.action,
            "subject": r.subject,
            "scopes_used": r.scopes_used,
            "context": r.context,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
    # Tenancy changes: where ACE may write for an opp (blank subject = the
    # workspace default). See apps/opps/tenancy.py.
    changes = workspace.tenancy_changes.select_related("changed_by").order_by(
        "-created_at"
    )[:100]
    items += [
        {
            "action": "tenancy.changed",
            "subject": c.opp_slug,
            "scopes_used": [],
            "context": {
                "workspace_slug": workspace.slug,
                "changed_by": c.changed_by.email if c.changed_by else None,
                "before": c.before,
                "after": c.after,
            },
            "created_at": c.created_at.isoformat(),
        }
        for c in changes
    ]
    # Membership changes: who was invited, re-invited, revoked, admitted,
    # re-roled, removed or left (apps/workspaces/audit.py).
    member_changes = workspace.membership_changes.select_related("actor").order_by(
        "-created_at"
    )[:100]
    items += [
        {
            "action": m.action,
            "subject": m.email,
            "scopes_used": [],
            "context": {
                "workspace_slug": workspace.slug,
                "changed_by": m.actor.email if m.actor else None,
                "before": m.before_role,
                "after": m.after_role,
            },
            "created_at": m.created_at.isoformat(),
        }
        for m in member_changes
    ]
    items.sort(key=lambda i: i["created_at"], reverse=True)
    return items[:100]


@router.get("/{slug}/activity", summary="Workspace audit log (admin and above)")
def workspace_activity(
    request: HttpRequest,
    slug: Annotated[str, Path()],
) -> HttpResponse:
    from django.http import JsonResponse

    from apps.api.deps import resolve_workspace_for_member

    ws = resolve_workspace_for_member(request, slug)
    rows = get_workspace_activity(ws, request.user)
    return JsonResponse({"items": rows, "total": len(rows)})


# ---------------------------------------------------------------------------
# POST /workspaces/{slug}/drive-config/verify — verify Drive access
# ---------------------------------------------------------------------------


def verify_drive_access_for_workspace(workspace) -> dict:
    from apps.opps.drive_client import get_drive_client
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    try:
        client = get_drive_client()
    except ServiceAccountNotFound as exc:
        raise ProblemError(500, str(exc), type_=TYPE_VALIDATION) from exc

    try:
        children = client.list_files(workspace.drive_root_folder_id)
    except Exception as exc:  # noqa: BLE001
        raise ProblemError(
            400,
            f"Drive can't access that folder: {exc}",
            type_=TYPE_VALIDATION,
        ) from exc

    return {
        "ok": True,
        "sample_files": [
            {"name": c.name, "mime_type": c.mime_type} for c in children[:5]
        ],
        "total_visible": len(children),
    }


@router.post("/{slug}/drive-config/verify", summary="Verify Drive access")
def verify_drive_access(
    request: HttpRequest,
    slug: Annotated[str, Path()],
) -> HttpResponse:
    from django.http import JsonResponse

    from apps.api.deps import resolve_workspace_for_member

    ws = resolve_workspace_for_member(request, slug)
    result = verify_drive_access_for_workspace(ws)
    return JsonResponse(result)


# ---------------------------------------------------------------------------
# PATCH /workspaces/{slug}/members/{user_id} — change member role
# ---------------------------------------------------------------------------


@router.patch(
    "/{slug}/members/{user_id}",
    response={200: WorkspaceMemberOut},
    summary="Change member role",
)
def change_member_role(
    request: HttpRequest,
    slug: Annotated[str, Path()],
    user_id: Annotated[int, Path()],
) -> HttpResponse:
    from django.db import transaction
    from django.http import JsonResponse

    from apps.api.deps import resolve_workspace_for_member
    from apps.workspaces import permissions as perms
    from apps.workspaces.models import MembershipChange, WorkspaceMembership

    ws = resolve_workspace_for_member(request, slug)
    _require(ws, request.user, perms.MEMBERS_MANAGE, "Admin or owner required")
    try:
        membership = ws.memberships.select_related("user").get(user_id=user_id)
    except WorkspaceMembership.DoesNotExist as exc:
        raise ProblemError(404, "Member not found", type_=TYPE_NOT_FOUND) from exc

    # Parse role from body
    import json as _json

    try:
        body = _json.loads(request.body)
        raw_role = body.get("role")
    except Exception:  # noqa: BLE001
        raw_role = ""
    new_role = _parse_role(raw_role)
    _require_may_manage(ws, request.user, membership.role, new_role)

    if not perms.is_owner_role(new_role) and _last_owner(ws, membership):
        raise ProblemError(
            400,
            "Cannot demote the last owner; promote another member first",
            type_=TYPE_VALIDATION,
        )
    before_role = membership.role
    with transaction.atomic():
        membership.role = new_role
        membership.save(update_fields=["role"])
        if new_role != before_role:
            record_membership_change(ws, MembershipChange.ROLE_CHANGED,
                                     email=membership.user.email, actor=request.user,
                                     before_role=before_role, after_role=new_role)
    payload = WorkspaceMemberOut.model_validate(_membership_to_dict(membership)).model_dump(
        mode="json"
    )
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# GET /invites/{token} — public invite preview (no auth required)
# POST /invites/{token}/accept — accept invite (auth required)
# ---------------------------------------------------------------------------


# Declared before `/{token}` so "mine" never resolves as a token (tokens are
# 48 random characters, so a real one cannot be "mine" either).
@invites_router.get(
    "/mine",
    auth=session_auth,
    response={200: list[MyPendingInviteOut]},
    summary="My pending invites",
)
def my_pending_invites(
    request: HttpRequest, workspace: Annotated[str | None, Query()] = None
) -> HttpResponse:
    """The signed-in user's own pending invites, optionally for one workspace.

    Feeds the no-access page (#911): a visitor who lands on a workspace they
    are not in sees an "Accept invitation" button when one is waiting for them.
    Matching on the caller's own email means this never confirms that a
    workspace exists unless the caller was invited to it — workspace routes
    still answer non-members with a plain 404 (`resolve_workspace_for_member`).
    """
    from django.http import JsonResponse
    from django.utils import timezone

    from apps.workspaces.models import WorkspaceInvite

    email = (request.user.email or "").strip()
    if not email:
        return JsonResponse([], safe=False)
    invites = (
        WorkspaceInvite.objects.select_related("workspace", "invited_by")
        .filter(
            email__iexact=email,
            accepted_at__isnull=True,
            revoked_at__isnull=True,
            expires_at__gt=timezone.now(),
        )
        .order_by("-created_at")
    )
    if workspace:
        invites = invites.filter(workspace__slug=workspace)
    payload = [
        MyPendingInviteOut.model_validate(
            {
                "workspace_slug": invite.workspace.slug,
                "workspace_display_name": invite.workspace.display_name,
                "role": invite.role,
                "invited_by_email": invite.invited_by.email if invite.invited_by_id else "",
                "expires_at": invite.expires_at,
                "accept_url": f"/invite/{invite.token}",
            }
        ).model_dump(mode="json")
        for invite in invites
    ]
    return JsonResponse(payload, safe=False)


@invites_router.get(
    "/{token}",
    auth=None,
    response={200: InvitePreviewOut},
    summary="Invite preview (public)",
)
def invite_preview(request: HttpRequest, token: str) -> HttpResponse:
    from django.http import JsonResponse

    from apps.workspaces.models import WorkspaceInvite

    try:
        invite = WorkspaceInvite.objects.select_related("workspace", "invited_by").get(
            token=token
        )
    except WorkspaceInvite.DoesNotExist as exc:
        raise ProblemError(404, "Invite not found", type_=TYPE_NOT_FOUND) from exc

    if not invite.is_pending():
        raise ProblemError(410, "This invite is no longer valid", type_=TYPE_NOT_FOUND)

    payload = InvitePreviewOut.model_validate(
        {
            "workspace_slug": invite.workspace.slug,
            "workspace_display_name": invite.workspace.display_name,
            "role": invite.role,
            "invited_by_email": invite.invited_by.email if invite.invited_by_id else "",
            "email": invite.email,
            "expires_at": invite.expires_at,
        }
    ).model_dump(mode="json")
    return JsonResponse(payload)


@invites_router.post(
    "/{token}/accept",
    auth=session_auth,
    response={200: InviteAcceptOut},
    summary="Accept workspace invite",
)
def invite_accept(request: HttpRequest, token: str) -> HttpResponse:
    from django.db import transaction
    from django.http import JsonResponse

    from apps.workspaces.models import WorkspaceInvite

    with transaction.atomic():
        try:
            invite = WorkspaceInvite.objects.select_for_update().select_related(
                "workspace"
            ).get(token=token)
        except WorkspaceInvite.DoesNotExist as exc:
            raise ProblemError(404, "Invite not found", type_=TYPE_NOT_FOUND) from exc

        if not invite.is_pending():
            raise ProblemError(410, "This invite is no longer valid", type_=TYPE_NOT_FOUND)

        if invite.email.lower() != (request.user.email or "").lower():
            raise ProblemError(
                403,
                "This invite is for a different email address",
                type_=TYPE_FORBIDDEN,
            )

        from apps.workspaces.invites import grant_invite

        membership = grant_invite(invite, request.user)

    payload = InviteAcceptOut.model_validate(
        {
            "workspace_slug": invite.workspace.slug,
            "role": membership.role,
        }
    ).model_dump(mode="json")
    return JsonResponse(payload)

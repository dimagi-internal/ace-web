# Workspaces, roles and per-opp tenancy

ace-web is multi-tenant. The unit of tenancy is the **Workspace**: a name, a Google
Drive root folder, and a member list with roles. Every opp lives in exactly one
workspace; each opp also records where its assets live in the other systems ACE writes
to (its **tenancy**). Start reading at `apps/workspaces/permissions.py` (what a role may
do), `apps/api/deps.py` (how an endpoint asks) and `apps/opps/tenancy.py`. Who may sign
in at all is `docs/architecture/auth.md`.

## Models

`apps/workspaces/models.py`: `Workspace` (slug primary key; `drive_root_folder_id`
UNIQUE across workspaces; `default_tenancy`), `WorkspaceMembership` (one row per
workspace + user, with a role), `WorkspaceInvite` (token, role, 14-day expiry,
`accepted_at` / `revoked_at`), and three audit tables — `MembershipChange`,
`TenancyChange`, and the clone/release records `RunClone` / `RunRelease` (those two are
the opp workbench's: `docs/architecture/opp-workbench.md`).

The `ace-drive` service account must be shared as Editor on a workspace's Drive root;
the onboarding wizard verifies it (`POST /api/workspaces/{slug}/drive-config/verify`,
`apps/workspaces/api.py::verify_drive_access`). The founding migration
(`apps/workspaces/migrations/0002_seed_dimagi_team.py`) seeds `dimagi-team` from
`ACE_DRIVE_ROOT_FOLDER_ID`; nothing reads that variable at runtime — each workspace's
folder is `Workspace.drive_root_folder_id`.

## Roles: decide by CAPABILITY, never by role name

Four roles, canopy-web's ladder: Owner > Admin > Editor > Viewer
(`WorkspaceMembership.ROLE_RANK`, the only place ordering lives). What each may do is
**one table**, `apps/workspaces/permissions.py::MINIMUM_ROLE`, with the capabilities and
what each protects documented in that module's docstring. In short: `read` is any
member; `content.write` and `decisions.write` need editor; `summary.team_view`,
`logs.read` and `members.manage` need admin; `own` (workspace settings, Drive root,
default and per-opp tenancy, cloning and releasing runs) is owner-only. An admin runs
the workspace but holds none of the owner's keys. **A viewer is read-only.**

Ask, by capability:
- `perms.can(user, workspace, capability)` / `perms.role_allows(role, capability)` /
  `perms.slugs_with(user, capability)` (`apps/workspaces/permissions.py`);
- in an endpoint, `apps/api/deps.py::resolve_workspace_for(request, slug, capability)`
  (or `resolve_workspace_for_member` + `require_capability`).

An unknown capability raises `KeyError` rather than reading as "no". *Enforced:*
`tests/test_roles_named_only_in_workspaces.py` fails the build on a role constant, a
role-name comparison or a role-set literal anywhere outside `apps/workspaces/`, because
a role spelled at a call site silently changes meaning when a role is inserted between
two others. Adding or moving a role is one edit to `MINIMUM_ROLE`.

Member management:
- An admin manages only members **strictly below** itself and grants only roles
  strictly below itself; only an owner makes an owner
  (`permissions.may_manage_member`, canopy-web's rule).
- The last owner can't be removed, demoted, or leave (`apps/workspaces/api.py`).
- Accepting an invite **never demotes**: an existing member moves to the higher of their
  role and the invite's (`apps/workspaces/invites.py::grant_invite`). Demotion is the
  explicit role-change PATCH.
- An invite with no role is Editor (`permissions.DEFAULT_ROLE`).

## Scoping and not leaking existence

Every opp / session / upload / video read is scoped by `request.user`'s memberships. A
non-member gets **404, not 403**, so a workspace's existence isn't leaked; a member whose
role falls short gets 403 (`apps/api/deps.py`). URLs are workspace-prefixed
(`/w/<slug>/…`); onboarding is `/welcome`, invites `/invite/<token>`, settings
`/w/<slug>/workspace-settings`.

Creating a workspace is internal-only (`login_gate.is_internal`,
`apps/workspaces/api.py::post_workspace`): invite-only login admits outside reviewers,
who may join the workspace they were invited to but not create new ones.

## Joining: invites and explicit memberships only

**There is no join-by-domain.** Workspace access comes only from an invite (emailed,
resendable) or an explicit membership. Being admitted by `ACE_ALLOWED_EMAIL_DOMAINS`
lets a person *sign in*; it never puts them in a workspace — a new Dimagi sign-in with
no invite lands on `/welcome`. `PATCH /api/workspaces/{slug}` refuses the retired
`auto_join_domains` field. *Enforced:*
`apps/auth/tests/test_admission_parity.py::test_domain_admission_joins_no_workspace`.

Invites (`apps/workspaces/api.py`):
- Creating one checks `may_manage_member` for the offered role and refuses (409) an
  address that is already a member. It is emailed with its accept link
  (`apps/workspaces/invite_email.py`); a failed send never fails the invite. **Resend**
  emails the same link with a fresh expiry. A pending invite is revoked with
  `DELETE /api/workspaces/{slug}/invites/{id}`.
- Accepting (`POST /api/invites/{token}/accept`, `invite_accept`) locks the row
  (`select_for_update`), requires it pending (410 otherwise) and addressed to the
  signed-in user's email (403 otherwise), then calls `grant_invite`.
- A pending invite also admits its address at sign-in (`login_gate.admission_rule`);
  after acceptance the membership does.

## Every membership change is audited

Invite sent / resent / revoked / accepted, role change, removal and leaving each write a
`MembershipChange` row through `apps/workspaces/audit.py::record_membership_change` —
the **only** writer — in the same transaction as the change, so the feed can't miss
one. The rows show in the workspace activity feed
(`GET /api/workspaces/{slug}/activity`, `logs.read` = admin and above), alongside
tenancy changes. Tests: `apps/workspaces/tests/test_membership_audit.py`.

## Per-opp tenancy

Tenancy is where an opp's assets live in each system ACE writes to: HQ project space,
Connect program-manager and holding orgs, OCS team, and the Connect program ids the
opp's runs act in. Schema: `apps/opps/tenancy.py::Tenancy` (every field optional — an
unset field means "not set up yet", which ACE's preflight reports rather than guessing).
The opp's Drive root is not stored there: an opp lives under its workspace's
`drive_root_folder_id`, which the read API reports alongside.

- **Every opp has one** (`OppWorkspace.tenancy`), copied from
  `Workspace.default_tenancy` when the opp is created. After that the opp's copy is the
  truth: changing the default never rewrites existing opps.
- **Owner-only writes** (`own`), because tenancy decides where ACE may *write*:
  `PATCH /api/w/{ws}/opps/{slug}/tenancy` (`apps/opps/tenancy_api.py::patch_opp_tenancy`)
  and `PATCH /api/workspaces/{slug}` with `default_tenancy`
  (`apps/workspaces/api.py::_set_default_tenancy`). A PATCH field set to null clears it;
  an absent field is kept (`tenancy.merge`). Every real change is a `TenancyChange` row
  (`tenancy.record_change`; blank `opp_slug` = the workspace default), shown in the
  activity feed. It must not live in a Drive file ACE itself edits on every run.
- **`connect_program_ids` is per-opp only** (`tenancy.OPP_ONLY_FIELDS`): a workspace
  default may not carry it, or every new opp would inherit another opp's programs.
  ACE's guard checks program-scoped labs writes against it, and labs can't delete most
  supply-chain records, so a write into the wrong program can't be undone. A PATCH
  replaces the list; `[]` clears it (stored absent, never `[]`). Filled by
  `manage.py backfill_connect_program_ids` (fill-empty-only, dry run by default) and by
  ACE adding a program it just created (an owner PATCH).
- **Reading** is any member: `GET /api/w/{ws}/opps/{slug}/tenancy`
  (`get_opp_tenancy`; `source` is `"workspace-default"` when the opp has no row yet).
  ACE's `bin/ace-bind` fetches it to lock a session to one opp's tenancy; ACE's tenancy
  guard (in the ACE repo) then refuses writes outside it.
- **Reviewers are not part of tenancy.** Who may *see* an opp is the workspace member
  list.
- `dimagi-team`'s opps carry ACE's shared tenants. `tenancy.TenancyAccess` answers "will
  a released reviewer be able to open this link?": only a link inside the opp's *own*
  tenancy, never one into the shared tenants (`SHARED_HQ_DOMAINS`,
  `SHARED_CONNECT_ORGS`, `SHARED_OCS_TEAMS`) — keep those in step with
  `apps/opps/migrations/0006_backfill_shared_tenancy.py`.

Copying a run into another workspace (`POST /api/w/{ws}/opps/{slug}/runs/{run}/clone`,
owner of both workspaces) and releasing it to reviewers: `docs/architecture/opp-workbench.md`.

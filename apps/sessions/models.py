"""Data models for ACE's Session/Message execution engine.

Session + Message are NOT chat-only: they're the record of every assistant
turn ACE drives, whether from a human typing (retired — see canopy-web) or a
programmatic run (``apps.opps.api::seeded_run``), which executes on canopy
(``apps.canopy.run_dispatch``). See the PR that retired the interactive chat UI (apps/sessions/
consumers.py, drafts.py, presence.py, routing.py, and the Draft/ShareToken
models) for why this app is not a "legacy chat app" in the narrow sense.

These models are designed to be:
- Append-only for messages: rows are created where a turn is dispatched, and
  after that only ``apps.canopy.run_state.reconcile_session`` updates an
  assistant row's status from canopy's turn state; nothing edits a row after
  status='complete'.
- Multi-player native (many-to-many user-session via SessionParticipant)
- Extensible to future modules via nullable opportunity_id, ocs_agent_id, idd_ref
"""
import gzip
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, models, transaction
from django.db.models import Q
from django.utils import timezone


def generate_slug() -> str:
    """8-character URL-safe random slug for sessions."""
    return secrets.token_urlsafe(6)[:8]


def generate_share_token() -> str:
    """24-byte URL-safe random token.

    The ``ShareToken`` model that used this as a field default is gone (the
    session-sharing feature retired with ace-web's own chat UI), but this
    function must stay: ``apps/sessions/migrations/0001_initial.py`` (an
    already-applied, already-shipped migration) references it by dotted path
    (``apps.sessions.models.generate_share_token``) as that historical
    field's ``default=``, and Django resolves that reference by importing
    this module every time the migration graph loads — including on a
    fresh/test database replaying history from migration 0001 forward, long
    after the field itself was dropped by a later migration. Removing this
    function breaks `manage.py migrate`/`makemigrations` with an
    AttributeError. Do not remove without first squashing migrations.
    """
    return secrets.token_urlsafe(24)


class Session(models.Model):
    BACKEND_KIND_CHOICES = [
        ("cli", "CLI (subscription)"),
        ("api", "API (key)"),
        ("mcp", "MCP-augmented API"),
    ]
    STATUS_CHOICES = [
        ("active", "Active"),
        ("archived", "Archived"),
        ("imported", "Imported"),
    ]
    SOURCE_CHOICES = [
        ("web", "Web"),
        ("upload", "Upload"),
    ]

    slug = models.CharField(max_length=32, unique=True, default=generate_slug)
    title = models.CharField(max_length=500, blank=True, default="")
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="owned_sessions"
    )
    backend_kind = models.CharField(max_length=16, choices=BACKEND_KIND_CHOICES, default="cli")
    backend_config = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="active")
    source = models.CharField(max_length=16, choices=SOURCE_CHOICES, default="web")

    # Placeholders for future modules. All nullable so adding modules later
    # does not require a schema migration.
    opportunity_id = models.BigIntegerField(null=True, blank=True)
    ocs_agent_id = models.CharField(max_length=200, null=True, blank=True)
    idd_ref = models.CharField(max_length=500, null=True, blank=True)
    cli_session_id = models.CharField(max_length=200, null=True, blank=True)

    # ACE opp linkage — the opp/run/step a run (or uploaded transcript) belongs
    # to; mirrored into the canopy session's metadata (docs/architecture/canopy.md).
    # Strings, not FKs: Opps live in Google Drive, not Postgres.
    opp_slug = models.CharField(max_length=64, blank=True, default="")
    opp_run_id = models.CharField(max_length=64, blank=True, default="")
    opp_step_skill = models.CharField(max_length=64, blank=True, default="")

    # The canopy Session this opp-run executes in (spec 2026-07-26). One
    # canopy Session per ace-web Session, which is already 1:1 with an
    # opp-run. Targeting the SESSION and not the agent is load-bearing:
    # canopy's one_executing_turn_per_agent constraint would serialize every
    # ACE run in the fleet to one at a time; one_executing_turn_per_session
    # matches ace's real shape (one turn per run, many runs at once).
    # Empty = this run has never been dispatched to canopy.
    canopy_session_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    # WHO holds `canopy_session_id` in canopy — the email of the principal that
    # created it. canopy makes a web session private to its creator, and a turn
    # sent into a session the agent's owner/admin started runs in that
    # session's FULL profile (canopy `session_writer`). So a resume by someone
    # other than the holder must not reuse it: it gets a canopy session of its
    # own, created as the person who clicked (apps/canopy/run_dispatch.py).
    # Empty = the run's owner (every session dispatched before this existed).
    canopy_session_actor = models.EmailField(blank=True, default="")

    # The HUMAN this run was started for, when the owner is an agent identity
    # acting on their behalf (apps/opps/attribution.py). `owner` stays the
    # authenticated actor; this is attribution. Empty = unknown / not
    # applicable (a human-started run records its own owner here too).
    requested_by = models.EmailField(blank=True, default="")

    workspace = models.ForeignKey(
        "ace_workspaces.Workspace",
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="sessions",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    cost_breakdown = models.JSONField(default=dict, blank=True)
    # Liveness beacon: stamped when a turn is dispatched to canopy
    # (`apps.canopy.run_dispatch`) and refreshed by
    # `apps.canopy.run_state.reconcile_session` while canopy reports the run
    # alive. A non-terminal turn (assistant message streaming/pending) whose
    # heartbeat has gone stale = nothing is driving the run any more. See
    # `interrupted()`.
    driver_heartbeat_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "sessions"
        indexes = [
            models.Index(fields=["status", "-created_at"]),
            models.Index(fields=["owner", "-created_at"]),
            models.Index(
                fields=["opp_slug", "opp_run_id", "opp_step_skill"],
                name="idx_session_opp_step",
            ),
        ]

    def __str__(self):
        return f"{self.slug}: {self.title or '(untitled)'}"

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = generate_slug()
        # Each attempt runs in its own savepoint so that a duplicate-slug
        # IntegrityError rolls back only this attempt and does not poison
        # an enclosing transaction (Django requires a fresh savepoint after
        # an IntegrityError before more queries can be issued).
        for _ in range(5):
            try:
                with transaction.atomic():
                    return super().save(*args, **kwargs)
            except IntegrityError:
                if not self.pk:
                    # Slug collision on insert — regenerate and retry
                    self.slug = generate_slug()
                    continue
                raise
        raise IntegrityError("Could not generate a unique slug after 5 attempts")

    @classmethod
    def create_with_owner(cls, *, owner, **kwargs) -> "Session":
        """Create a Session AND the owner SessionParticipant row atomically.

        The read paths (`/api/sessions/<slug>`, messages list, consumer auth)
        require the user to be a SessionParticipant. Creating a session
        without that row makes it invisible to its own owner, which caused
        a real "Loading chat…" hang in the Workbench. Every production
        call site must go through this helper; `Session.objects.create`
        direct is reserved for tests that need fine-grained participant
        control.
        """
        with transaction.atomic():
            session = cls.objects.create(owner=owner, **kwargs)
            SessionParticipant.objects.create(
                session=session, user=owner, role="owner",
            )
        return session

    # Default staleness window: 3x the 30s subprocess heartbeat. A driver that
    # hasn't beaten in this long is gone, not merely quiet.
    DRIVER_STALE_SECONDS = 90

    # How far back the post-deploy resume scope reaches. A deploy drains its
    # tasks within minutes; anything killed longer ago than this is not "this
    # deploy" — it's an ancient corpse or an old user-stop, which must NOT be
    # revived on every subsequent deploy.
    RESUME_MAX_AGE_SECONDS = 1800  # 30 min

    @classmethod
    def resumable_after_deploy(
        cls, max_age_seconds: int | None = None, grace_seconds: int | None = None
    ):
        """The post-deploy hook's resume scope — runs killed mid-flight
        RECENTLY, covering BOTH kill modes an ECS deploy produces:

          (A) hard kill (SIGKILL / task vanishes) → the assistant turn is left
              non-terminal (streaming/pending) with a recent-but-stale beat;
          (B) graceful cancel (SIGTERM — the COMMON drain path, 30s grace) →
              the driver's signal handler marks the turn
              ``error: 'cancelled (partial: N chars)'`` before exiting.

        ``interrupted()`` only sees (A); (B) was discovered by live validation
        (ECS sends SIGTERM first, so most deploy-kills are gracefully cancelled,
        not left streaming). Both are resumable from run_state.yaml; a genuine
        logic error (``canopy-dispatch: ...``) is not (its detail doesn't start
        with ``cancelled``).

        Age-bounded by ``max_age_seconds`` so undateable null-heartbeat corpses
        and day-old user-stops aren't revived on every deploy. The single
        ``/{slug}/resume`` endpoint bypasses this gate (explicit operator
        intent); only the bulk post-deploy sweep uses it."""
        grace = cls.DRIVER_STALE_SECONDS if grace_seconds is None else grace_seconds
        max_age = cls.RESUME_MAX_AGE_SECONDS if max_age_seconds is None else max_age_seconds
        now = timezone.now()
        stale = now - timedelta(seconds=grace)
        floor = now - timedelta(seconds=max_age)
        hard_kill = Q(
            messages__role="assistant",
            messages__status__in=("streaming", "pending"),
            driver_heartbeat_at__lt=stale,
            driver_heartbeat_at__gte=floor,
        )
        graceful_cancel = Q(
            messages__role="assistant",
            messages__status="error",
            messages__error_detail__startswith="cancelled",
            messages__completed_at__gte=floor,
        )
        return cls.objects.filter(hard_kill | graceful_cancel).distinct()

    @classmethod
    def interrupted(cls, grace_seconds: int | None = None):
        """Sessions whose run died mid-flight: a non-terminal assistant turn
        (status streaming/pending) with no live driver (heartbeat null or
        older than `grace_seconds`). Deterministic — survives the task that
        was driving the run being replaced, since it reads only the DB.

        This is the resume candidate set: each is a run that should still be
        running but isn't. A cleanly-finished run has status='complete'
        (excluded); a still-live run has a fresh heartbeat (excluded)."""
        grace = cls.DRIVER_STALE_SECONDS if grace_seconds is None else grace_seconds
        cutoff = timezone.now() - timedelta(seconds=grace)
        return (
            cls.objects.filter(
                messages__role="assistant",
                messages__status__in=("streaming", "pending"),
            )
            .filter(Q(driver_heartbeat_at__isnull=True) | Q(driver_heartbeat_at__lt=cutoff))
            .distinct()
        )


class SessionParticipant(models.Model):
    ROLE_CHOICES = [
        ("owner", "Owner"),
        ("editor", "Editor"),
        ("viewer", "Viewer"),
    ]

    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="participants")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="session_memberships"
    )
    role = models.CharField(max_length=16, choices=ROLE_CHOICES, default="editor")
    joined_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "session_participants"
        constraints = [
            models.UniqueConstraint(fields=["session", "user"], name="unique_participant"),
        ]
        indexes = [
            models.Index(fields=["session", "last_seen_at"]),
        ]

    def __str__(self):
        return f"{self.user_id} in session {self.session_id} as {self.role}"


class Message(models.Model):
    ROLE_CHOICES = [
        ("user", "User"),
        ("assistant", "Assistant"),
        ("system", "System"),
        ("tool_use", "Tool use"),
        ("tool_result", "Tool result"),
    ]
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("streaming", "Streaming"),
        ("complete", "Complete"),
        ("error", "Error"),
    ]

    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="messages")
    turn_index = models.IntegerField()
    role = models.CharField(max_length=16, choices=ROLE_CHOICES)
    sender_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sent_messages",
    )
    content = models.JSONField()
    plaintext = models.TextField(blank=True, default="")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="pending")
    # The canopy Turn this assistant message is executed by (spec 2026-07-26).
    # ace-web owns this mapping because canopy's send route builds its own
    # origin_ref and takes none from the caller — see run_dispatch.py.
    canopy_turn_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    error_detail = models.TextField(null=True, blank=True)
    # Set explicitly by the consumer when streaming begins (Plan 1B/1C).
    # Distinct from `created_at`, which is set on row insert.
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"[{self.session_id}] turn {self.turn_index} ({self.role})"

    class Meta:
        db_table = "messages"
        constraints = [
            models.UniqueConstraint(
                fields=["session", "turn_index"], name="unique_session_turn"
            ),
        ]
        ordering = ["session_id", "turn_index"]


class IngestUpload(models.Model):
    session = models.ForeignKey(
        Session, on_delete=models.CASCADE, related_name="ingest_records"
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="uploads"
    )
    source_path = models.CharField(max_length=1000, blank=True, default="")
    raw_bytes = models.BigIntegerField(default=0)
    line_count = models.IntegerField(default=0)
    cli_session_id = models.CharField(max_length=200, blank=True, default="")
    # SHA-256 of the raw uploaded JSONL bytes — secondary dedup key for
    # transcripts that lack a usable session id (e.g. early or malformed
    # Claude Code interactive transcripts). Indexed for the existence
    # check in apps/ingest/views.upload. See issue #274.
    content_sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)
    # Gzipped raw JSONL bytes — feeds the on-demand session structure view
    # (apps/sessions/views.py::session_structure). Nullable so older uploads
    # (pre-this-PR) and tests that don't care can omit it. Postgres TOAST
    # transparently out-of-lines large values.
    raw_jsonl_gz = models.BinaryField(null=True, blank=True)
    # Where these bytes came from (spec 2026-07-26, item 5).
    #   "local"  — SOURCE OF RECORD. An uploaded transcript (POST /api/ingest/
    #              upload) or a pre-canopy live capture. Never refetched.
    #   "canopy" — a CACHE of canopy's per-turn retained transcripts, keyed by
    #              `canopy_turn_ids`. canopy is the source of record; this row
    #              exists so /structure does not pull up to 100 MB per turn over
    #              HTTP on every page view. Safe to delete; it rebuilds.
    SOURCE_LOCAL, SOURCE_CANOPY = "local", "canopy"
    SOURCE_CHOICES = [(SOURCE_LOCAL, "Local"), (SOURCE_CANOPY, "Canopy")]
    source = models.CharField(max_length=16, choices=SOURCE_CHOICES, default=SOURCE_LOCAL)
    # The canopy Turn ids this cache was built from, in turn order. Cache key:
    # a differing list means refetch. Always empty for source="local".
    canopy_turn_ids = models.JSONField(default=list, blank=True)
    workspace = models.ForeignKey(
        "ace_workspaces.Workspace",
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="ingest_uploads",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Upload {self.id} to session {self.session_id}"

    def read_raw_jsonl(self) -> str | None:
        """Decompress and decode the persisted JSONL bytes.

        Returns None for rows uploaded before raw_jsonl_gz was added.
        """
        if not self.raw_jsonl_gz:
            return None
        return gzip.decompress(bytes(self.raw_jsonl_gz)).decode("utf-8")

    class Meta:
        db_table = "ingest_uploads"

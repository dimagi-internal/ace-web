"""ORM models for the opps Workbench.

Intentionally lightweight. Drive remains the source of truth for opp
*content* (idea.md, pdd.md, artifacts, state.yaml, run history). This
Postgres row is just the workspace wrapper — pins the display name, the
currently-attached working chat session, and created-by metadata.

See: docs/specs/2026-04-15-web-native-opp-lifecycle-design.md § 4.2.
"""
from django.conf import settings
from django.db import models


class OppWorkspace(models.Model):
    """Per-opp workspace row. Phase B (2026-04-27) pivoted the primary key
    from `slug` (globally unique) to a synthetic `id` (BigAutoField) so
    `slug` can be unique-per-Workspace instead. The `workspace` FK is now
    non-nullable; the data migration in `ace_workspaces.0002` populated it
    for every existing row before this pivot landed."""

    slug = models.CharField(max_length=64)
    display_name = models.CharField(max_length=200)
    working_session = models.ForeignKey(
        "ace_sessions.Session",
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="opp_working_for",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_opps",
    )
    tags = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Free-form tags for grouping related opps (e.g. iterations of "
            "the same idea). Future UI: tag filter + side-by-side compare. "
            "See docs/plans/2026-04-20-drop-multi-run-simplify.md."
        ),
    )
    # Where this opp's assets live in each system ACE writes to — HQ project
    # space, Connect orgs, OCS team. Copied from the
    # workspace's default at creation. Shape: apps.opps.tenancy.Tenancy.
    tenancy = models.JSONField(default=dict, blank=True)
    # The PovGrad content library program (a record id in the canopy
    # workspace app `povgrad-library`) this opp is designed from. Chosen on
    # the opp's Program design tab the first time; blank = not linked.
    # Spec: ace docs/superpowers/specs/2026-12-10-povgrad-library-app-and-ace-web-embed.md
    library_program_id = models.CharField(max_length=128, null=True, blank=True, default=None)
    # The linked program's name and version as the library names them
    # ("Smallholder Seasonal", "v0.7"), so a person sees the name rather than
    # the key. Filled from the start-run payload, or backfilled from the
    # current build's program file; blank on older rows until then.
    library_program_name = models.CharField(max_length=200, null=True, blank=True, default=None)
    library_program_version = models.CharField(max_length=64, null=True, blank=True, default=None)
    workspace = models.ForeignKey(
        "ace_workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="opps",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "opp_workspaces"
        unique_together = [("workspace", "slug")]
        indexes = [
            models.Index(fields=["-created_at"]),
            models.Index(fields=["slug"]),
        ]

    def __str__(self):
        return f"{self.workspace.slug}/{self.slug}: {self.display_name}"


class ArchivedRun(models.Model):
    """A run hidden from the workbench's default views (opp list, Runs tab,
    activity feed) until someone opens the archive page.

    The record lives here, never in the run's Drive folder: archiving changes
    what ace-web SHOWS and nothing else, so Drive, Connect, HQ and OCS are
    untouched and the run keeps its public summary link. Unarchiving deletes
    the row.
    """

    workspace = models.ForeignKey(
        "ace_workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="archived_runs",
    )
    opp_slug = models.CharField(max_length=64)
    run_id = models.CharField(max_length=64)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="+",
    )
    archived_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "opp_archived_runs"
        unique_together = [("workspace", "opp_slug", "run_id")]
        ordering = ["-archived_at"]


class Simulation(models.Model):
    """A time-based simulation, stored first-class (no Drive read on view).

    ``payload`` is the viewer payload ``apps.opps.simulations.build_simulation``
    produces, minus the per-step rows (``SimulationStep``), with every capture
    reference written as an ``asset:<key>`` token that the read path turns into
    a URL. Drive stays the authoring export ACE writes; ``POST .../sync``
    copies it here. Spec: docs/specs/2026-12-09-simulation-first-class-storage.md
    """

    workspace = models.ForeignKey(
        "ace_workspaces.Workspace", on_delete=models.CASCADE, related_name="simulations")
    opp_slug = models.CharField(max_length=64)
    sim_id = models.CharField(max_length=128)
    title = models.CharField(max_length=300, blank=True, default="")
    payload = models.JSONField(default=dict)
    source_folder_id = models.CharField(max_length=128, blank=True, default="")
    source_updated_at = models.CharField(max_length=64, blank=True, default="")
    synced_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)
    #: An opt-in read-only link for people outside the workspace: null (the
    #: default) means nothing about this simulation is public. A member with
    #: ``content.write`` creates it; turning it off nulls it, and the old link
    #: then 404s exactly like a link that never existed.
    share_token = models.CharField(max_length=64, null=True, blank=True, unique=True)
    shared_at = models.DateTimeField(null=True, blank=True)
    shared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+")

    class Meta:
        db_table = "opp_simulations"
        unique_together = [("workspace", "opp_slug", "sim_id")]
        indexes = [models.Index(fields=["workspace", "sim_id"])]

    def __str__(self):
        return f"{self.workspace_id}/{self.opp_slug}/{self.sim_id}"


class SimulationStep(models.Model):
    """One step (frame) of a stored simulation: its time, label, panels,
    gallery, links and numbers, as the viewer reads them."""

    simulation = models.ForeignKey(Simulation, on_delete=models.CASCADE, related_name="steps")
    index = models.PositiveIntegerField()
    dir = models.CharField(max_length=200)
    label = models.CharField(max_length=500, blank=True, default="")
    day = models.IntegerField(null=True, blank=True)
    data = models.JSONField(default=dict)

    class Meta:
        db_table = "opp_simulation_steps"
        unique_together = [("simulation", "index")]
        ordering = ["index"]


class SimulationAsset(models.Model):
    """A capture (image, panel JSON) in object storage. ``key`` is content
    addressed (sha256), so an object never changes and is served with a
    one-year immutable cache header. ``drive_file_id`` + ``drive_modified``
    let a re-sync skip files it already holds."""

    simulation = models.ForeignKey(Simulation, on_delete=models.CASCADE, related_name="assets")
    key = models.CharField(max_length=300)
    name = models.CharField(max_length=300, blank=True, default="")
    content_type = models.CharField(max_length=100, default="application/octet-stream")
    size = models.BigIntegerField(default=0)
    drive_file_id = models.CharField(max_length=128, blank=True, default="")
    drive_modified = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "opp_simulation_assets"
        # One row per Drive file; two files with the same bytes share a key.
        unique_together = [("simulation", "drive_file_id")]
        indexes = [models.Index(fields=["simulation", "key"])]

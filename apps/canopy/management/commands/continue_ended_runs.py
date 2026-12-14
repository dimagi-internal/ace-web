"""Continue ACE runs whose canopy turn ended normally with phases still pending.

The cron/CLI twin of ``POST /sessions/continue-ended``; see
``apps/canopy/run_continue.py`` for what qualifies and what never does.
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Continue ACE runs whose turn ended normally with phases left (never past a blocker)."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", default="", help="Limit to one workspace slug.")

    def handle(self, *args, **options):
        from apps.canopy.run_continue import continue_ended_runs

        workspace = None
        if options["workspace"]:
            from apps.workspaces.models import Workspace

            workspace = Workspace.objects.get(slug=options["workspace"])
        out = continue_ended_runs(workspace)
        for key in ("continued", "failed", "skipped"):
            for r in out[key]:
                self.stdout.write(f"{key}: {r['slug']} {r['opp_run_id']} {r['reason']}")

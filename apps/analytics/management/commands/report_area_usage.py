"""Send ace-web's area manifest and weekly usage to canopy (apps/analytics/canopy_report.py)."""

from datetime import date

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Report product areas and weekly area usage to canopy. Safe to repeat."

    def add_arguments(self, parser):
        which = parser.add_mutually_exclusive_group()
        which.add_argument("--week", type=date.fromisoformat,
                           help="Send one week: any day in it, YYYY-MM-DD.")
        which.add_argument("--weeks", type=int, default=2,
                           help="Send the last N complete weeks (default 2, so a failed "
                                "weekly send is repeated by the next one).")

    def handle(self, *args, **options):
        from apps.analytics import canopy_report
        from apps.analytics.usage import last_complete_week, monday_of

        if options["week"]:
            weeks = [monday_of(options["week"])]
            if weeks[0] > last_complete_week():
                raise CommandError("that week is not complete yet")
        elif options["weeks"] < 1:
            raise CommandError("--weeks must be at least 1")
        else:
            weeks = canopy_report.recent_weeks(options["weeks"])
        if not canopy_report.send(weeks):
            raise CommandError("a send failed; its status code is in the log")

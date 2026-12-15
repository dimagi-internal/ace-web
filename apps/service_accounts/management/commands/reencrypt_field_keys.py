"""Re-key stored service-account credentials onto FIELD_ENCRYPTION_KEY (what the
service_accounts 0002 migration does).

Run it after a rolling deploy to pick up any row an old task wrote under the
legacy SECRET_KEY scheme while the migration had already run. Idempotent.
It also moves rows off ACE_FIELD_ENCRYPTION_KEY_FALLBACKS onto the current
field key: the second step of a field-key rotation (apps/common/field_keys.py).
Drop a fallback only once this reports ``unreadable: 0``.
``--to-legacy`` puts everything back, before rolling back to older code.
"""

from django.core.management.base import BaseCommand

from apps.common.field_keys import reencrypt_service_accounts
from apps.service_accounts.models import ServiceAccount


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("--to-legacy", action="store_true")

    def handle(self, *args, to_legacy=False, **options):
        accounts = reencrypt_service_accounts(ServiceAccount, to_legacy=to_legacy)
        self.stdout.write(f"service accounts: {accounts}")

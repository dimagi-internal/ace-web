"""Re-key stored credentials onto FIELD_ENCRYPTION_KEY (what the 0003/0002 migrations do).

Run it after a rolling deploy to pick up any row an old task wrote under the
legacy SECRET_KEY scheme while the migration had already run. Idempotent.
It also moves rows off ACE_FIELD_ENCRYPTION_KEY_FALLBACKS onto the current
field key: the second step of a field-key rotation (apps/common/field_keys.py).
Drop a fallback only once this reports ``unreadable: 0``.
``--to-legacy`` puts everything back, before rolling back to older code.
"""

from django.core.management.base import BaseCommand
from django.db import connection

from apps.common.field_keys import reencrypt_service_accounts, reencrypt_user_credentials
from apps.common.models import UserCredential
from apps.service_accounts.models import ServiceAccount


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("--to-legacy", action="store_true")

    def handle(self, *args, to_legacy=False, **options):
        table = UserCredential._meta.db_table
        creds = reencrypt_user_credentials(connection, table, to_legacy=to_legacy)
        accounts = reencrypt_service_accounts(ServiceAccount, to_legacy=to_legacy)
        self.stdout.write(f"user credentials: {creds}")
        self.stdout.write(f"service accounts: {accounts}")

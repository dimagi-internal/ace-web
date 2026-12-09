"""Move ServiceAccount.credential_encrypted from SHA256(SECRET_KEY) to a FIELD_ENCRYPTION_KEY subkey.

Idempotent and reversible; see apps/common/field_keys.py.
"""

from django.db import migrations


def forward(apps, schema_editor):
    from apps.common.field_keys import reencrypt_service_accounts

    result = reencrypt_service_accounts(apps.get_model("service_accounts", "ServiceAccount"))
    print(f"\n  service accounts re-keyed: {result}")


def backward(apps, schema_editor):
    from apps.common.field_keys import reencrypt_service_accounts

    model = apps.get_model("service_accounts", "ServiceAccount")
    print(
        f"\n  service accounts back on legacy key: {reencrypt_service_accounts(model, to_legacy=True)}"
    )


class Migration(migrations.Migration):
    dependencies = [("service_accounts", "0001_initial")]

    operations = [migrations.RunPython(forward, backward)]

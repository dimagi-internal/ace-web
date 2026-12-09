"""Move UserCredential.blob_encrypted from SECRET_KEY-derived keys to FIELD_ENCRYPTION_KEY.

Idempotent and reversible (reverse puts every row back under the legacy keys,
for a rollback to code older than apps/common/field_keys.py).
"""

from django.db import migrations


def forward(apps, schema_editor):
    from apps.common.field_keys import reencrypt_user_credentials

    table = apps.get_model("common", "UserCredential")._meta.db_table
    print(
        f"\n  user credentials re-keyed: {reencrypt_user_credentials(schema_editor.connection, table)}"
    )


def backward(apps, schema_editor):
    from apps.common.field_keys import reencrypt_user_credentials

    table = apps.get_model("common", "UserCredential")._meta.db_table
    result = reencrypt_user_credentials(schema_editor.connection, table, to_legacy=True)
    print(f"\n  user credentials back on legacy keys: {result}")


class Migration(migrations.Migration):
    dependencies = [("common", "0002_user_credential")]

    operations = [migrations.RunPython(forward, backward)]

"""Delete ace-web's stored Nova credential rows.

ace-web no longer has its own Nova sign-in: runs execute on canopy runners,
which reach Nova with ACE's vault key. The OAuth blob and the registered
OAuth client lived in two ``SystemConfig`` key-value rows; nothing reads
them any more, so the stale credential is removed rather than left behind.
The table itself is shared (it also holds the Claude credential) and stays.
"""
from django.db import migrations

_NOVA_KEYS = ("nova_credentials_blob", "nova_oauth_client")


def delete_nova_rows(apps, schema_editor):
    SystemConfig = apps.get_model("common", "SystemConfig")
    SystemConfig.objects.filter(key__in=_NOVA_KEYS).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("common", "0003_reencrypt_user_credentials"),
    ]

    operations = [
        migrations.RunPython(delete_nova_rows, migrations.RunPython.noop),
    ]

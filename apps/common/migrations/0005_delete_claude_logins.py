"""Delete every Claude login ace-web stored, and the table that held them.

ace-web no longer runs Claude itself (runs execute on canopy), and no one's
Claude login should be used by it. Removed:

- ``UserCredential``: each person's uploaded Claude login;
- the shared login and its cache in ``SystemConfig`` (``claude_credentials_blob``,
  ``claude_oauth_token``, ``cli_validation_state``), which were stored as plain text.

The rows are deleted, not archived; a rollback recreates an empty table.
"""
from django.db import migrations

_CLAUDE_KEYS = ("claude_credentials_blob", "claude_oauth_token", "cli_validation_state")


def delete_claude_logins(apps, schema_editor):
    SystemConfig = apps.get_model("common", "SystemConfig")
    UserCredential = apps.get_model("common", "UserCredential")
    shared = SystemConfig.objects.filter(key__in=_CLAUDE_KEYS).delete()[0]
    personal = UserCredential.objects.all().delete()[0]
    print(f"\n  deleted Claude logins: {personal} personal, {shared} shared-login rows")


class Migration(migrations.Migration):
    dependencies = [("common", "0004_delete_nova_credentials")]

    operations = [
        migrations.RunPython(delete_claude_logins, migrations.RunPython.noop),
        migrations.DeleteModel(name="UserCredential"),
    ]

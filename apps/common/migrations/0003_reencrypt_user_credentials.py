"""Once: moved UserCredential.blob_encrypted onto FIELD_ENCRYPTION_KEY.

Now a no-op. ace-web stores no Claude logins: 0005 deletes the table, and the
encryption package this re-keying needed is gone. Every database that had rows
ran the real version before this file changed.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("common", "0002_user_credential")]

    operations = [migrations.RunPython(migrations.RunPython.noop, migrations.RunPython.noop)]

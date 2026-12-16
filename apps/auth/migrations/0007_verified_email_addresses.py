"""Every existing account's address, as allauth knows it, is verified.

Everyone here was admitted through an invite, an admin, or an identity provider
(Google checks `email_verified`; Connect is CommCare HQ's account), so their address
is already proven. Without this row allauth's mandatory verification would mail a
code at each existing password user's next sign-in. That sign-in still has to enrol
a second factor (apps/auth/mfa_enforcement.py) — nothing here skips it — and their
existing password hashes (Argon2 / PBKDF2) keep working unchanged.
"""
from django.db import migrations


def add_verified_addresses(apps, schema_editor):
    User = apps.get_model("ace_auth", "User")
    EmailAddress = apps.get_model("account", "EmailAddress")
    have = {(uid, (email or "").lower())
            for uid, email in EmailAddress.objects.values_list("user_id", "email")}
    with_primary = set(EmailAddress.objects.filter(primary=True).values_list("user_id", flat=True))
    rows = []
    for uid, email in User.objects.values_list("pk", "email").iterator():
        email = (email or "").strip().lower()
        if not email or (uid, email) in have:
            continue
        rows.append(EmailAddress(user_id=uid, email=email, verified=True,
                                 primary=uid not in with_primary))
    EmailAddress.objects.bulk_create(rows, batch_size=500)


class Migration(migrations.Migration):

    dependencies = [
        ("ace_auth", "0006_mfa_event"),
        ("account", "0009_emailaddress_unique_primary_email"),
    ]

    operations = [
        migrations.RunPython(add_verified_addresses, migrations.RunPython.noop),
    ]

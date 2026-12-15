from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('opps', '0013_oppworkspace_library_program_id'),
    ]

    operations = [
        migrations.AddField(
            model_name='oppworkspace',
            name='library_program_name',
            field=models.CharField(blank=True, default=None, max_length=200, null=True),
        ),
        migrations.AddField(
            model_name='oppworkspace',
            name='library_program_version',
            field=models.CharField(blank=True, default=None, max_length=64, null=True),
        ),
    ]

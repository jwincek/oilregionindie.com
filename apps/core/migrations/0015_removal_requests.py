from django.db import migrations, models

CHOICES = [
    ("profile", "Profile"),
    ("post", "Community Post"),
    ("endorsement", "Endorsement"),
    ("user", "User"),
    ("event", "Event"),
    ("reply", "Community Reply"),
    ("product", "Product"),
    ("removal", "Removal request"),
]


def delete_sign_in_log(apps, schema_editor):
    """Addresses of past sign-ins, which are no longer recorded."""
    apps.get_model("axes", "AccessLog").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [
        ("axes", "0010_accessattemptexpiration"),
        ("core", "0014_profile_update_label"),
    ]

    operations = [
        migrations.AlterField(
            model_name="report",
            name="content_type",
            field=models.CharField(choices=CHOICES, max_length=20),
        ),
        migrations.AlterField(
            model_name="historicalreport",
            name="content_type",
            field=models.CharField(choices=CHOICES, max_length=20),
        ),
        migrations.RunPython(delete_sign_in_log, migrations.RunPython.noop),
    ]

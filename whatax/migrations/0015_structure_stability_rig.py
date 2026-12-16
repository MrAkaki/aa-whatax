# Hand-authored migration.
from django.db import migrations, models

_RIG_CHOICES = [("none", "None"), ("t1", "Stability I"), ("t2", "Stability II")]


class Migration(migrations.Migration):

    dependencies = [
        ("whatax", "0014_notices_and_dead_threshold"),
    ]

    operations = [
        migrations.AddField(
            model_name="miningstructure",
            name="detected_stability_rig",
            field=models.CharField(
                blank=True,
                choices=_RIG_CHOICES,
                help_text="Stability rig read from corp assets; blank = never read (no assets token).",
                max_length=4,
            ),
        ),
        migrations.AddField(
            model_name="miningstructure",
            name="stability_rig_override",
            field=models.CharField(
                blank=True,
                choices=_RIG_CHOICES,
                help_text="Admin-set stability rig; blank = use the detected one.",
                max_length=4,
            ),
        ),
        migrations.AddField(
            model_name="miningstructure",
            name="rigs_synced_at",
            field=models.DateTimeField(
                blank=True, null=True, help_text="Last time rigs were read from corp assets."
            ),
        ),
        migrations.AlterField(
            model_name="registeredtoken",
            name="purpose",
            field=models.CharField(
                choices=[
                    ("structures", "Structures & moons"),
                    ("wallet", "Payment wallet"),
                    ("assets", "Rig detection (corp assets)"),
                ],
                max_length=16,
            ),
        ),
    ]

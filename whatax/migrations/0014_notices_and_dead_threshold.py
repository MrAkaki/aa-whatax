# Hand-authored migration.
import django.core.validators
from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("whatax", "0013_characters_kos"),
    ]

    operations = [
        migrations.AddField(
            model_name="moonextraction",
            name="notified_despawn_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="moonextraction",
            name="notified_jackpot_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="taxconfiguration",
            name="dead_threshold",
            field=models.DecimalField(
                decimal_places=4,
                default=Decimal("0.925"),
                max_digits=5,
                validators=[
                    django.core.validators.MinValueValidator(Decimal("0.5")),
                    django.core.validators.MaxValueValidator(Decimal("1")),
                ],
                help_text="Fraction of a belt's good ore mined before it is flagged dead, e.g. 0.925.",
            ),
        ),
    ]

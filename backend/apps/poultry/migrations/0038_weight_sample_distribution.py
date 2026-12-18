from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("poultry", "0037_bird_stock_take")]

    operations = [
        migrations.AddField(
            model_name="batchweightsample",
            name="individual_weights_g",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="batchweightsample",
            name="min_weight_g",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="batchweightsample",
            name="max_weight_g",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
    ]

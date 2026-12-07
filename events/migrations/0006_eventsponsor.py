import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0005_event_upcoming_status"),
    ]

    operations = [
        migrations.CreateModel(
            name="EventSponsor",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=120)),
                ("logo", models.ImageField(blank=True, max_length=500, null=True, upload_to="event_sponsors/%Y/%m/")),
                ("website_url", models.URLField(blank=True, null=True)),
                (
                    "blurb",
                    models.CharField(
                        blank=True,
                        help_text="One line about the sponsor, shown under their name.",
                        max_length=200,
                        null=True,
                    ),
                ),
                (
                    "tier",
                    models.CharField(
                        choices=[
                            ("headline", "Headline Sponsor"),
                            ("major", "Major Sponsor"),
                            ("supporting", "Supporting Sponsor"),
                            ("partner", "Partner"),
                        ],
                        db_index=True,
                        default="partner",
                        max_length=20,
                    ),
                ),
                ("display_order", models.PositiveIntegerField(default=0)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "event",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="sponsors",
                        to="events.event",
                    ),
                ),
            ],
            options={
                "db_table": "event_sponsors",
                "ordering": ["display_order", "created_at"],
            },
        ),
        migrations.AddIndex(
            model_name="eventsponsor",
            index=models.Index(fields=["event", "is_active"], name="event_spons_event_i_0c1f3a_idx"),
        ),
    ]

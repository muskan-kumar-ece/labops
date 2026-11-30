"""Initial Notification & NotificationPreference tables (DD §8.1-8.2)."""

from __future__ import annotations

from django.db import migrations, models

import apps.core.models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Notification",
            fields=[
                (
                    "id",
                    apps.core.models.UUID7Field(
                        default=apps.core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("tenant_id", models.UUIDField(db_index=True, editable=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("recipient_membership_id", models.UUIDField()),
                ("event_type", models.CharField(max_length=120)),
                (
                    "channel",
                    models.CharField(
                        choices=[
                            ("IN_APP", "In-App"),
                            ("EMAIL", "Email"),
                            ("BOTH", "In-App & Email"),
                        ],
                        default="IN_APP",
                        max_length=16,
                    ),
                ),
                ("title", models.CharField(max_length=200)),
                ("body", models.TextField()),
                (
                    "action_url",
                    models.CharField(blank=True, default="", max_length=255),
                ),
                ("is_read", models.BooleanField(default=False)),
                ("read_at", models.DateTimeField(blank=True, null=True)),
                (
                    "delivery_status",
                    models.CharField(
                        choices=[
                            ("PENDING", "Pending"),
                            ("SENT", "Sent"),
                            ("FAILED", "Failed"),
                            ("SKIPPED", "Skipped"),
                        ],
                        default="SENT",
                        max_length=16,
                    ),
                ),
                ("dedup_key", models.CharField(blank=True, default="", max_length=160)),
            ],
            options={
                "db_table": "notifications",
                "ordering": ("-created_at",),
            },
        ),
        migrations.CreateModel(
            name="NotificationPreference",
            fields=[
                (
                    "id",
                    apps.core.models.UUID7Field(
                        default=apps.core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("tenant_id", models.UUIDField(db_index=True, editable=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("membership_id", models.UUIDField()),
                (
                    "event_category",
                    models.CharField(
                        choices=[
                            ("SYSTEM_BILLING", "System & Billing Alerts"),
                            ("SECURITY", "Security & Account Alerts"),
                            ("ORGANIZATION", "Organization & Staff"),
                            ("MAINTENANCE", "Equipment Maintenance"),
                            ("CALIBRATION", "Calibration Alerts"),
                            ("INVENTORY", "Inventory & Low Stock"),
                            ("BOOKINGS", "Bookings & Approvals"),
                            ("RESEARCH_PROJECTS", "Research Projects"),
                            ("RESEARCH_MILESTONES", "Research Milestones"),
                            ("INDUSTRY_MOUS", "Industry & MoU Expiries"),
                        ],
                        max_length=48,
                    ),
                ),
                ("in_app_enabled", models.BooleanField(default=True)),
                ("email_enabled", models.BooleanField(default=True)),
            ],
            options={
                "db_table": "notification_preferences",
                "ordering": ("event_category",),
            },
        ),
        migrations.AddConstraint(
            model_name="notification",
            constraint=models.UniqueConstraint(
                condition=models.Q(("dedup_key", ""), _negated=True),
                fields=("tenant_id", "recipient_membership_id", "dedup_key"),
                name="uq_notifications_dedup_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="notification",
            constraint=models.CheckConstraint(
                condition=models.Q(channel__in=["IN_APP", "EMAIL", "BOTH"]),
                name="chk_notifications_channel",
            ),
        ),
        migrations.AddConstraint(
            model_name="notification",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    delivery_status__in=["PENDING", "SENT", "FAILED", "SKIPPED"]
                ),
                name="chk_notifications_delivery_status",
            ),
        ),
        migrations.AddIndex(
            model_name="notification",
            index=models.Index(
                condition=models.Q(is_read=False),
                fields=["tenant_id", "recipient_membership_id", "-created_at"],
                name="idx_notifications_unread",
            ),
        ),
        migrations.AddConstraint(
            model_name="notificationpreference",
            constraint=models.UniqueConstraint(
                fields=("tenant_id", "membership_id", "event_category"),
                name="uq_notif_pref_member_cat",
            ),
        ),
        migrations.AddConstraint(
            model_name="notificationpreference",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    event_category__in=[
                        "SYSTEM_BILLING",
                        "SECURITY",
                        "ORGANIZATION",
                        "MAINTENANCE",
                        "CALIBRATION",
                        "INVENTORY",
                        "BOOKINGS",
                        "RESEARCH_PROJECTS",
                        "RESEARCH_MILESTONES",
                        "INDUSTRY_MOUS",
                    ]
                ),
                name="chk_notif_pref_category",
            ),
        ),
    ]

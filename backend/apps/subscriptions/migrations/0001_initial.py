"""Initial SubscriptionPlan, Subscription & SubscriptionEntitlement tables."""

from __future__ import annotations

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

import apps.core.models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="SubscriptionPlan",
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
                ("code", models.CharField(max_length=32)),
                ("name", models.CharField(max_length=100)),
                (
                    "billing_interval",
                    models.CharField(
                        choices=[("ANNUAL", "Annual")],
                        default="ANNUAL",
                        max_length=16,
                    ),
                ),
                ("base_price_paise", models.BigIntegerField(default=0)),
                ("is_custom_pricing", models.BooleanField(default=False)),
                ("default_grace_period_days", models.IntegerField(default=15)),
                ("default_limits", models.JSONField(default=dict)),
                ("includes_all_modules", models.BooleanField(default=True)),
                ("is_active", models.BooleanField(default=True)),
                ("sort_order", models.IntegerField(default=0)),
                (
                    "created_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "subscription_plans",
                "ordering": ("sort_order", "code"),
            },
        ),
        migrations.CreateModel(
            name="Subscription",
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
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("PENDING_ACTIVATION", "Pending Activation"),
                            ("PILOT", "Pilot"),
                            ("ACTIVE", "Active"),
                            ("GRACE_PERIOD", "Grace Period (Restricted)"),
                            ("EXPIRED_RESTRICTED", "Expired (Read-Only + Exports)"),
                            ("CANCELLED", "Cancelled"),
                        ],
                        default="PENDING_ACTIVATION",
                        max_length=24,
                    ),
                ),
                ("starts_at", models.DateTimeField()),
                ("expires_at", models.DateTimeField()),
                ("grace_period_days", models.IntegerField(default=15)),
                (
                    "renewal_status",
                    models.CharField(
                        choices=[
                            ("UPCOMING", "Upcoming"),
                            ("INVOICE_ISSUED", "Invoice Issued"),
                            ("RENEWED", "Renewed"),
                            ("NOT_RENEWING", "Not Renewing"),
                        ],
                        default="UPCOMING",
                        max_length=24,
                    ),
                ),
                (
                    "custom_annual_price_paise",
                    models.BigIntegerField(blank=True, null=True),
                ),
                ("activated_by_user_id", models.UUIDField(blank=True, null=True)),
                (
                    "created_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "plan",
                    models.ForeignKey(
                        db_column="plan_id",
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="subscriptions",
                        to="subscriptions.subscriptionplan",
                    ),
                ),
            ],
            options={
                "db_table": "subscriptions",
                "ordering": ("-created_at",),
            },
        ),
        migrations.CreateModel(
            name="SubscriptionEntitlement",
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
                (
                    "entitlement_key",
                    models.CharField(
                        choices=[
                            ("max_campuses", "Max Campuses"),
                            ("max_laboratories", "Max Laboratories"),
                            ("max_assets", "Max Assets"),
                            ("max_staff_users", "Max Staff Users"),
                            ("max_student_profiles", "Max Student Profiles"),
                            ("max_research_projects", "Max Faculty Research Projects"),
                            ("max_student_projects", "Max Student Projects"),
                            ("max_innovation_projects", "Max Innovation Projects"),
                            ("max_companies", "Max Industry Companies"),
                            ("max_storage_bytes", "Max Storage Bytes"),
                        ],
                        max_length=40,
                    ),
                ),
                ("limit_value", models.BigIntegerField(default=0)),
                ("is_unlimited", models.BooleanField(default=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "subscription",
                    models.ForeignKey(
                        db_column="subscription_id",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="entitlements",
                        to="subscriptions.subscription",
                    ),
                ),
            ],
            options={
                "db_table": "subscription_entitlements",
                "ordering": ("entitlement_key",),
            },
        ),
        migrations.AddConstraint(
            model_name="subscriptionplan",
            constraint=models.UniqueConstraint(
                fields=("code",), name="uq_subscription_plans_code"
            ),
        ),
        migrations.AddConstraint(
            model_name="subscriptionplan",
            constraint=models.CheckConstraint(
                condition=models.Q(includes_all_modules=True),
                name="chk_subscription_plans_all_modules",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscriptionplan",
            constraint=models.CheckConstraint(
                condition=models.Q(base_price_paise__gte=0),
                name="chk_subscription_plans_price_nonneg",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscriptionplan",
            constraint=models.CheckConstraint(
                condition=models.Q(default_grace_period_days__gte=0),
                name="chk_subscription_plans_grace_nonneg",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscriptionplan",
            constraint=models.CheckConstraint(
                condition=models.Q(billing_interval__in=["ANNUAL"]),
                name="chk_subscription_plans_interval",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscription",
            constraint=models.UniqueConstraint(
                fields=("tenant_id", "id"), name="uq_subscriptions_tenant_id"
            ),
        ),
        migrations.AddConstraint(
            model_name="subscription",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    status__in=[
                        "PENDING_ACTIVATION",
                        "PILOT",
                        "ACTIVE",
                        "GRACE_PERIOD",
                    ]
                ),
                fields=("tenant_id",),
                name="uq_sub_active_per_tenant",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscription",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    status__in=[
                        "PENDING_ACTIVATION",
                        "PILOT",
                        "ACTIVE",
                        "GRACE_PERIOD",
                        "EXPIRED_RESTRICTED",
                        "CANCELLED",
                    ]
                ),
                name="chk_subscriptions_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscription",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    renewal_status__in=[
                        "UPCOMING",
                        "INVOICE_ISSUED",
                        "RENEWED",
                        "NOT_RENEWING",
                    ]
                ),
                name="chk_subscriptions_renewal_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscription",
            constraint=models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("starts_at")),
                name="chk_subscriptions_expires_gt_starts",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscription",
            constraint=models.CheckConstraint(
                condition=models.Q(grace_period_days__gte=0),
                name="chk_subscriptions_grace_nonneg",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscription",
            constraint=models.CheckConstraint(
                condition=models.Q(custom_annual_price_paise__isnull=True)
                | models.Q(custom_annual_price_paise__gte=0),
                name="chk_subscriptions_custom_price_nonneg",
            ),
        ),
        migrations.AddIndex(
            model_name="subscription",
            index=models.Index(
                fields=["status", "expires_at"], name="idx_subscriptions_status_exp"
            ),
        ),
        migrations.AddConstraint(
            model_name="subscriptionentitlement",
            constraint=models.UniqueConstraint(
                fields=("tenant_id", "subscription", "entitlement_key"),
                name="uq_sub_entitlement_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscriptionentitlement",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    entitlement_key__in=[
                        "max_campuses",
                        "max_laboratories",
                        "max_assets",
                        "max_staff_users",
                        "max_student_profiles",
                        "max_research_projects",
                        "max_student_projects",
                        "max_innovation_projects",
                        "max_companies",
                        "max_storage_bytes",
                    ]
                ),
                name="chk_entitlement_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscriptionentitlement",
            constraint=models.CheckConstraint(
                condition=models.Q(limit_value__gte=0),
                name="chk_entitlement_limit_nonneg",
            ),
        ),
    ]

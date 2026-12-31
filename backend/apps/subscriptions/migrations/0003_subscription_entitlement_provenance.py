"""Add SubscriptionEntitlement.source provenance column and constraint (G4-Q7)."""

from __future__ import annotations

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("subscriptions", "0002_subscriptions_constraints_and_rls"),
    ]

    operations = [
        migrations.AddField(
            model_name="subscriptionentitlement",
            name="source",
            field=models.CharField(
                choices=[
                    ("PLAN_DEFAULT", "Plan Default"),
                    ("TENANT_OVERRIDE", "Tenant Override"),
                    ("LEGACY_UNKNOWN", "Legacy Unknown"),
                ],
                default="LEGACY_UNKNOWN",
                max_length=24,
            ),
        ),
        migrations.AlterField(
            model_name="subscriptionentitlement",
            name="source",
            field=models.CharField(
                choices=[
                    ("PLAN_DEFAULT", "Plan Default"),
                    ("TENANT_OVERRIDE", "Tenant Override"),
                    ("LEGACY_UNKNOWN", "Legacy Unknown"),
                ],
                default="TENANT_OVERRIDE",
                max_length=24,
            ),
        ),
        migrations.AddConstraint(
            model_name="subscriptionentitlement",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    source__in=[
                        "PLAN_DEFAULT",
                        "TENANT_OVERRIDE",
                        "LEGACY_UNKNOWN",
                    ]
                ),
                name="chk_entitlement_source",
            ),
        ),
    ]

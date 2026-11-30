"""Notifications & NotificationPreferences FKs and Tier-3 FORCE RLS."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0001_initial"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
    ]

    operations = [
        tenant_fk_runsql("notifications", "fk_notifications_tenant"),
        composite_fk_runsql(
            table_name="notifications",
            constraint_name="fk_notifications_recipient",
            columns=("tenant_id", "recipient_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="CASCADE",
        ),
        tier3_rls_runsql("notifications"),
        tenant_fk_runsql("notification_preferences", "fk_notif_prefs_tenant"),
        composite_fk_runsql(
            table_name="notification_preferences",
            constraint_name="fk_notif_prefs_membership",
            columns=("tenant_id", "membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="CASCADE",
        ),
        tier3_rls_runsql("notification_preferences"),
    ]

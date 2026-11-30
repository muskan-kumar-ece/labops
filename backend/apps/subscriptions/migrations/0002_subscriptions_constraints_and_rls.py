"""Subscriptions FKs, Tier-1/Tier-2 FORCE RLS policies & privilege least-privilege."""

from __future__ import annotations

from django.db import migrations

from apps.core.sql_migrations import (
    composite_fk_runsql,
    tenant_fk_runsql,
    tier3_rls_runsql,
)

_PLANS_GRANTS_SQL = """
REVOKE INSERT, UPDATE, DELETE ON subscription_plans FROM labops_app;
GRANT SELECT ON subscription_plans TO labops_app;
GRANT SELECT, INSERT, UPDATE ON subscription_plans TO labops_platform_admin;
""".strip()

_PLANS_GRANTS_REVERSE_SQL = """
REVOKE SELECT, INSERT, UPDATE ON subscription_plans FROM labops_platform_admin;
GRANT SELECT, INSERT, UPDATE, DELETE ON subscription_plans TO labops_app;
""".strip()

_SUBSCRIPTIONS_EXTRA_SQL = """
ALTER TABLE subscriptions
    ADD CONSTRAINT fk_subscriptions_activated_by
    FOREIGN KEY (activated_by_user_id) REFERENCES users (id) ON DELETE SET NULL;
REVOKE INSERT, UPDATE, DELETE ON subscriptions FROM labops_app;
GRANT SELECT, INSERT, UPDATE ON subscriptions TO labops_platform_admin;
CREATE POLICY platform_admin_subscriptions_access ON subscriptions
    AS PERMISSIVE FOR ALL TO labops_platform_admin
    USING (true) WITH CHECK (true);
""".strip()

_SUBSCRIPTIONS_EXTRA_REVERSE_SQL = """
DROP POLICY IF EXISTS platform_admin_subscriptions_access ON subscriptions;
REVOKE SELECT, INSERT, UPDATE ON subscriptions FROM labops_platform_admin;
GRANT INSERT, UPDATE, DELETE ON subscriptions TO labops_app;
ALTER TABLE subscriptions DROP CONSTRAINT IF EXISTS fk_subscriptions_activated_by;
""".strip()

_ENTITLEMENTS_EXTRA_SQL = """
REVOKE INSERT, UPDATE, DELETE ON subscription_entitlements FROM labops_app;
GRANT SELECT, INSERT, UPDATE ON subscription_entitlements TO labops_platform_admin;
CREATE POLICY platform_admin_entitlements_access ON subscription_entitlements
    AS PERMISSIVE FOR ALL TO labops_platform_admin
    USING (true) WITH CHECK (true);
""".strip()

_ENTITLEMENTS_EXTRA_REVERSE_SQL = """
DROP POLICY IF EXISTS platform_admin_entitlements_access
    ON subscription_entitlements;
REVOKE SELECT, INSERT, UPDATE ON subscription_entitlements
    FROM labops_platform_admin;
GRANT INSERT, UPDATE, DELETE ON subscription_entitlements TO labops_app;
""".strip()


class Migration(migrations.Migration):
    dependencies = [
        ("subscriptions", "0001_initial"),
        ("accounts", "0002_user_session_fk_and_grants"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
    ]

    operations = [
        migrations.RunSQL(
            sql=_PLANS_GRANTS_SQL,
            reverse_sql=_PLANS_GRANTS_REVERSE_SQL,
        ),
        tenant_fk_runsql("subscriptions", "fk_subscriptions_tenant"),
        tier3_rls_runsql("subscriptions", for_actions="SELECT"),
        migrations.RunSQL(
            sql=_SUBSCRIPTIONS_EXTRA_SQL,
            reverse_sql=_SUBSCRIPTIONS_EXTRA_REVERSE_SQL,
        ),
        tenant_fk_runsql("subscription_entitlements", "fk_sub_entitlements_tenant"),
        composite_fk_runsql(
            table_name="subscription_entitlements",
            constraint_name="fk_sub_entitlements_subscription",
            columns=("tenant_id", "subscription_id"),
            ref_table="subscriptions",
            ref_columns=("tenant_id", "id"),
            on_delete="CASCADE",
        ),
        tier3_rls_runsql("subscription_entitlements", for_actions="SELECT"),
        migrations.RunSQL(
            sql=_ENTITLEMENTS_EXTRA_SQL,
            reverse_sql=_ENTITLEMENTS_EXTRA_REVERSE_SQL,
        ),
    ]

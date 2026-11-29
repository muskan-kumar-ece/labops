"""Grant platform_admin user MFA reset & status column update capability."""

from __future__ import annotations

from django.db import migrations

_GRANT_ADMIN_USER_UPDATE_SQL = """
GRANT UPDATE (
    mfa_enabled,
    mfa_secret_encrypted,
    mfa_recovery_hashes,
    status,
    updated_at
) ON users TO labops_platform_admin;
""".strip()

_REVOKE_ADMIN_USER_UPDATE_SQL = """
REVOKE UPDATE ON users FROM labops_platform_admin;
""".strip()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_user_session_fk_and_grants"),
    ]

    operations = [
        migrations.RunSQL(
            sql=_GRANT_ADMIN_USER_UPDATE_SQL,
            reverse_sql=_REVOKE_ADMIN_USER_UPDATE_SQL,
        ),
    ]

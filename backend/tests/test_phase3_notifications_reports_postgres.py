"""Real PG 16 integration, RLS, dedup, mandatory billing & export tests (M3.5)."""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from unittest.mock import MagicMock, patch

import pytest
from django.db import DatabaseError, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.core.models import generate_uuid7
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import tenant_context
from apps.notifications.models import (
    Notification,
    NotificationCategory,
    NotificationPreference,
)
from apps.notifications.services import dispatch_notification_to_member
from apps.organizations.auth import ACCESS_COOKIE_NAME
from apps.organizations.models import (
    InstitutionType,
    Membership,
    MembershipStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.outbox.models import OutboxEvent
from apps.outbox.services import OutboxService, dispatch_outbox_batch
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.reports.models import DataExport, ExportJobStatus, ExportType
from apps.reports.services import execute_data_export_job
from apps.subscriptions.models import Subscription, SubscriptionStatus
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


@pytest.mark.postgres_rls
class TestPhase3NotificationsReportsPostgresIntegration(TransactionTestCase):
    """Verify notifications/preferences/data_exports FORCE RLS & expired export."""

    databases = ("default", "platform_admin")

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        user_ids = getattr(self, "_cleanup_users", [])
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        if user_ids:
            with platform_admin_db_context():
                UserSession.objects.filter(user_id__in=user_ids).delete()
        for conn in connections.all():
            conn.close()

    def test_notifications_dedup_mandatory_and_expired_restricted_export(self) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            connections, expected_test_db_name=expected_db
        )
        self._cleanup_tenants: list[uuid.UUID] = []
        self._cleanup_users: list[uuid.UUID] = []

        tag = generate_uuid7().hex[-12:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            OutboxEvent.objects.using("platform_admin").filter(
                processing_status="PENDING"
            ).update(processing_status="PROCESSED", processed_at=timezone.now())
            admin_user = User.objects.create_platform_admin(
                f"nr-admin-{tag}@labops.internal",
                "NRAdminPass!2026",
                full_name="NR Admin",
                platform_permissions=["platform.tenants.manage"],
            )
            admin_user.mfa_enabled = True
            admin_user.save(update_fields=["mfa_enabled"])
            admin_tokens = _create_session_for_user(
                user=admin_user,
                tenant_id=None,
                membership=None,
                mfa_verified_at=timezone.now(),
                ip_address="127.0.0.1",
                user_agent="pytest-pg16",
            )
        self._cleanup_users.append(admin_user.id)
        admin_client = APIClient()
        admin_client.cookies[ACCESS_COOKIE_NAME] = admin_tokens.access_jwt

        onb_a = admin_client.post(
            "/api/v1/platform/tenants/",
            {
                "name": f'=HYPERLINK("http://evil") NR Uni {tag}',
                "slug": f"nr-a-{tag}",
                "institution_type": InstitutionType.ENGINEERING_COLLEGE,
                "legal_name": f"NR Trust A {tag}",
                "billing_email": f"bill-nr-a-{tag}@labops.internal",
                "owner_email": f"own-nr-a-{tag}@labops.internal",
                "owner_full_name": "Owner NR A",
                "status": TenantStatus.ACTIVE,
                "reason": "test notifications + exports",
            },
            format="json",
        )
        assert onb_a.status_code == 201
        tenant_a_id = uuid.UUID(onb_a.json()["tenant"]["id"])
        self._cleanup_tenants.append(tenant_a_id)

        onb_b = admin_client.post(
            "/api/v1/platform/tenants/",
            {
                "name": f"NR Uni B {tag}",
                "slug": f"nr-b-{tag}",
                "institution_type": InstitutionType.PRIVATE_UNIVERSITY,
                "legal_name": f"NR Trust B {tag}",
                "billing_email": f"bill-nr-b-{tag}@labops.internal",
                "owner_email": f"own-nr-b-{tag}@labops.internal",
                "owner_full_name": "Owner NR B",
                "status": TenantStatus.ACTIVE,
                "reason": "test isolation B",
            },
            format="json",
        )
        assert onb_b.status_code == 201
        tenant_b_id = uuid.UUID(onb_b.json()["tenant"]["id"])
        self._cleanup_tenants.append(tenant_b_id)

        with platform_admin_db_context():
            owner_a = User.objects.create_user(
                email=f"own-nr-a-{tag}@labops.internal",
                full_name="=SUM(1,1) Owner A",
                password=f"NROwnerPassA!{tag}",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            owner_b = User.objects.create_user(
                email=f"own-nr-b-{tag}@labops.internal",
                full_name="Owner B",
                password=f"NROwnerPassB!{tag}",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            self._cleanup_users.extend([owner_a.id, owner_b.id])
            Tenant.objects.filter(id=tenant_a_id).update(
                status=TenantStatus.EXPIRED_RESTRICTED
            )
            sub_a = Subscription.objects.for_tenant(tenant_a_id).first()
            assert sub_a is not None
            sub_a.status = SubscriptionStatus.EXPIRED_RESTRICTED
            sub_a.save(update_fields=["status", "updated_at"])

        with tenant_context(tenant_a_id):
            seeded_a = seed_tenant_default_roles(tenant_a_id)
            member_a = Membership.objects.create(
                tenant_id=tenant_a_id,
                user_id=owner_a.id,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a_id,
                membership_id=member_a.id,
                role_id=seeded_a.owner_role.id,
            )

        with tenant_context(tenant_b_id):
            seeded_b = seed_tenant_default_roles(tenant_b_id)
            member_b = Membership.objects.create(
                tenant_id=tenant_b_id,
                user_id=owner_b.id,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b_id,
                membership_id=member_b.id,
                role_id=seeded_b.owner_role.id,
            )

        with platform_admin_db_context():
            tok_a = _create_session_for_user(
                user=owner_a,
                tenant_id=tenant_a_id,
                membership=member_a,
                mfa_verified_at=timezone.now(),
                ip_address="127.0.0.1",
                user_agent="pytest-pg16",
            )
            tok_b = _create_session_for_user(
                user=owner_b,
                tenant_id=tenant_b_id,
                membership=member_b,
                mfa_verified_at=timezone.now(),
                ip_address="127.0.0.1",
                user_agent="pytest-pg16",
            )

        client_a = APIClient()
        client_a.cookies[ACCESS_COOKIE_NAME] = tok_a.access_jwt
        client_b = APIClient()
        client_b.cookies[ACCESS_COOKIE_NAME] = tok_b.access_jwt

        # 1. Preferences: SYSTEM_BILLING cannot be muted (400), MAINTENANCE can be muted
        assert (
            client_a.put(
                "/api/v1/notifications/preferences/",
                {
                    "preferences": [
                        {
                            "event_category": NotificationCategory.SYSTEM_BILLING,
                            "in_app_enabled": False,
                            "email_enabled": False,
                        }
                    ]
                },
                format="json",
            ).status_code
            == 400
        )
        assert (
            client_a.put(
                "/api/v1/notifications/preferences/",
                {
                    "preferences": [
                        {
                            "event_category": NotificationCategory.MAINTENANCE,
                            "in_app_enabled": False,
                            "email_enabled": False,
                        }
                    ]
                },
                format="json",
            ).status_code
            == 200
        )

        # 2. Outbox consumer + dedup_key idempotency + cross-tenant FK rejection
        with tenant_context(tenant_a_id):
            OutboxService.publish(
                event_type="billing.subscription.expired",
                aggregate_type="subscription",
                aggregate_id=sub_a.id,
                tenant_id=tenant_a_id,
                data={"subscription_id": str(sub_a.id)},
                idempotency_key=f"exp-nr:{tag}",
                schedule_kick=False,
            )
        dispatch_outbox_batch(limit=25, jitter=False)

        with tenant_context(tenant_a_id):
            alerts = list(
                Notification.objects.filter(
                    tenant_id=tenant_a_id, recipient_membership_id=member_a.id
                )
            )
            assert len(alerts) >= 1
            # Same dedup_key returns existing without raising or duplicating row
            dup_alert = dispatch_notification_to_member(
                tenant_id=tenant_a_id,
                recipient_membership_id=member_a.id,
                event_type="billing.subscription.expired",
                title="Dup",
                body="Dup",
                dedup_key=alerts[-1].dedup_key,
                send_email=False,
            )
            assert dup_alert is not None
            assert dup_alert.id == alerts[-1].id

            # Composite FK blocks cross-tenant recipient_membership_id
            with (
                pytest.raises(DatabaseError),
                connections["default"].cursor() as cur,
            ):
                cur.execute(
                    """
                    INSERT INTO notifications (
                        id, tenant_id, created_at, recipient_membership_id,
                        event_type, channel, title, body, action_url,
                        is_read, delivery_status, dedup_key
                    ) VALUES (
                        %s, %s, now(), %s, 'x', 'IN_APP', 't', 'b', '',
                        false, 'SENT', ''
                    );
                    """,
                    [str(generate_uuid7()), str(tenant_a_id), str(member_b.id)],
                )

        # 3. API Inbox read + unread_count + cross-tenant B sees 0 notifications
        r_inbox = client_a.get("/api/v1/notifications/")
        assert r_inbox.status_code == 200
        assert r_inbox.json()["unread_count"] >= 1
        notif_id = r_inbox.json()["results"][0]["id"]
        assert (
            client_b.post(f"/api/v1/notifications/{notif_id}/read/").status_code == 404
        )
        assert (
            client_a.post(f"/api/v1/notifications/{notif_id}/read/").status_code == 200
        )

        # 4. EXPIRED_RESTRICTED DataExport (FULL_TENANT_ARCHIVE & USERS_CSV)
        r_queue = client_a.post(
            "/api/v1/organization/exports/",
            {"export_type": ExportType.FULL_TENANT_ARCHIVE},
            format="json",
        )
        assert r_queue.status_code == 202
        exp_id = uuid.UUID(r_queue.json()["id"])

        uploaded_blobs: dict[str, bytes] = {}
        s3_mock = MagicMock()
        s3_mock.put_object.side_effect = lambda **kw: uploaded_blobs.__setitem__(
            kw["Key"], kw["Body"]
        )
        s3_mock.generate_presigned_url.return_value = "https://s3.local/exp-dl"
        cfg = ObjectStorageConfig(
            bucket_name="pg16-export-bucket",
            region="ap-south-1",
            endpoint_url="",
            access_key_id="AKIA_PG16",
            secret_access_key="SECRET_PG16",
        )
        with (
            patch(
                "apps.documents.services.get_object_storage_config", return_value=cfg
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
            patch("apps.reports.services.get_object_storage_config", return_value=cfg),
        ):
            job_done = execute_data_export_job(tenant_id=tenant_a_id, export_id=exp_id)
            assert job_done.status == ExportJobStatus.COMPLETED
            assert job_done.file_record is not None
            raw_zip = uploaded_blobs[job_done.file_record.s3_key]
            with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
                members_json = zf.read("memberships.json").decode("utf-8")
                assert "password_hash" not in members_json
                assert "mfa_secret" not in members_json
                assert json.loads(members_json)[0]["email"] == owner_a.email

            # Also verify USERS_CSV neutralizes '=SUM(1,1)' formula in full_name
            r_csv = client_a.post(
                "/api/v1/organization/exports/",
                {"export_type": ExportType.USERS_CSV},
                format="json",
            )
            assert r_csv.status_code == 202
            csv_job = execute_data_export_job(
                tenant_id=tenant_a_id, export_id=uuid.UUID(r_csv.json()["id"])
            )
            assert csv_job.file_record is not None
            csv_text = uploaded_blobs[csv_job.file_record.s3_key].decode("utf-8")
            assert "'=SUM(1,1) Owner A" in csv_text

            # Download URL allowed under EXPIRED_RESTRICTED, 404 for Tenant B
            r_dl = client_a.get(f"/api/v1/organization/exports/{exp_id}/download/")
            assert r_dl.status_code == 200
            assert r_dl.json()["download_url"] == "https://s3.local/exp-dl"
            assert (
                client_b.get(
                    f"/api/v1/organization/exports/{exp_id}/download/"
                ).status_code
                == 404
            )

        with tenant_context(tenant_b_id):
            assert DataExport.objects.filter(id=exp_id).count() == 0
            assert (
                NotificationPreference.objects.filter(tenant_id=tenant_a_id).count()
                == 0
            )
            assert OutboxEvent.objects.filter(tenant_id=tenant_a_id).count() == 0

"""M5.6 additive schema, provenance FKs, constraints, and preflight checks."""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from typing import Any

import django.db.models.functions.text
import django.db.models.lookups
from django.db import migrations, models

from apps.core.sql_migrations import composite_fk_runsql

_PREFLIGHT_TABLES: tuple[str, ...] = (
    "publications",
    "publication_authors",
    "patents",
)


@contextmanager
def _pg_preflight_select_policies(connection: Any) -> Any:
    """Temporarily allow table-owner preflight SELECT under FORCE RLS."""
    created_policies: list[tuple[str, str]] = []
    with connection.cursor() as cursor:
        for table_name in _PREFLIGHT_TABLES:
            cursor.execute(
                "SELECT 1 FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename = %s "
                "AND tableowner = CURRENT_USER",
                [table_name],
            )
            if cursor.fetchone() is None:
                continue
            policy_name = f"_tmp_m56_preflight_{table_name}"
            cursor.execute(
                f"CREATE POLICY {policy_name} ON {table_name} "
                f"FOR SELECT TO CURRENT_USER USING (true);"
            )
            created_policies.append((table_name, policy_name))
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            for table_name, policy_name in reversed(created_policies):
                cursor.execute(f"DROP POLICY IF EXISTS {policy_name} ON {table_name};")


def _preflight_postgresql(connection: Any) -> None:
    """Verify legacy PG rows satisfy every M5.6 constraint before DDL."""
    with _pg_preflight_select_policies(connection), connection.cursor() as cursor:
        cursor.execute(
            "SELECT tenant_id, LOWER(BTRIM(doi)), COUNT(*) "
            "FROM publications "
            "WHERE BTRIM(doi) <> '' "
            "GROUP BY tenant_id, LOWER(BTRIM(doi)) "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1;"
        )
        if (row := cursor.fetchone()) is not None:
            raise ValueError(
                "M5.6 migration preflight failed: duplicate normalized DOI "
                f"'{row[1]}' found for tenant {row[0]}."
            )

        cursor.execute(
            "SELECT id, publication_year "
            "FROM publications "
            "WHERE publication_year < 1900 OR publication_year > 2100 "
            "LIMIT 1;"
        )
        if (row := cursor.fetchone()) is not None:
            raise ValueError(
                "M5.6 migration preflight failed: publication "
                f"{row[0]} has out-of-range publication_year {row[1]}."
            )

        cursor.execute(
            "SELECT tenant_id, UPPER(BTRIM(jurisdiction)), "
            "UPPER(BTRIM(application_number)), COUNT(*) "
            "FROM patents "
            "GROUP BY tenant_id, UPPER(BTRIM(jurisdiction)), "
            "UPPER(BTRIM(application_number)) "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1;"
        )
        if (row := cursor.fetchone()) is not None:
            raise ValueError(
                "M5.6 migration preflight failed: duplicate normalized patent "
                f"({row[1]}, {row[2]}) found for tenant {row[0]}."
            )

        cursor.execute(
            "SELECT tenant_id, publication_id, COUNT(*) "
            "FROM publication_authors "
            "WHERE is_corresponding = TRUE "
            "GROUP BY tenant_id, publication_id "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1;"
        )
        if (row := cursor.fetchone()) is not None:
            raise ValueError(
                "M5.6 migration preflight failed: multiple corresponding authors "
                f"found for publication {row[1]} in tenant {row[0]}."
            )

        cursor.execute(
            "SELECT tenant_id, publication_id, membership_id, COUNT(*) "
            "FROM publication_authors "
            "WHERE membership_id IS NOT NULL "
            "GROUP BY tenant_id, publication_id, membership_id "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1;"
        )
        if (row := cursor.fetchone()) is not None:
            raise ValueError(
                "M5.6 migration preflight failed: duplicate membership author "
                f"{row[2]} found for publication {row[1]} in tenant {row[0]}."
            )

        cursor.execute(
            "SELECT tenant_id, publication_id, student_profile_id, COUNT(*) "
            "FROM publication_authors "
            "WHERE student_profile_id IS NOT NULL "
            "GROUP BY tenant_id, publication_id, student_profile_id "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1;"
        )
        if (row := cursor.fetchone()) is not None:
            raise ValueError(
                "M5.6 migration preflight failed: duplicate student author "
                f"{row[2]} found for publication {row[1]} in tenant {row[0]}."
            )

        cursor.execute(
            "SELECT id FROM publication_authors "
            "WHERE NOT ("
            "(membership_id IS NOT NULL AND student_profile_id IS NULL "
            "AND external_author_name = '') "
            "OR (membership_id IS NULL AND student_profile_id IS NOT NULL "
            "AND external_author_name = '') "
            "OR (membership_id IS NULL AND student_profile_id IS NULL "
            "AND BTRIM(external_author_name) <> '')"
            ") "
            "LIMIT 1;"
        )
        if (row := cursor.fetchone()) is not None:
            raise ValueError(
                "M5.6 migration preflight failed: publication_author "
                f"{row[0]} violates strict 3-way identity XOR."
            )


def _preflight_orm(apps: Any) -> None:
    """Verify legacy rows satisfy every M5.6 constraint on non-PG backends."""
    Publication = apps.get_model("researchops", "Publication")
    PublicationAuthor = apps.get_model("researchops", "PublicationAuthor")
    Patent = apps.get_model("researchops", "Patent")

    doi_counts: Counter[tuple[Any, str]] = Counter()
    for pub in Publication.objects.all().only(
        "id", "tenant_id", "doi", "publication_year"
    ):
        if pub.publication_year < 1900 or pub.publication_year > 2100:
            raise ValueError(
                "M5.6 migration preflight failed: publication "
                f"{pub.id} has out-of-range publication_year {pub.publication_year}."
            )
        normalized_doi = (pub.doi or "").strip().lower()
        if normalized_doi:
            doi_key = (pub.tenant_id, normalized_doi)
            doi_counts[doi_key] += 1
            if doi_counts[doi_key] > 1:
                raise ValueError(
                    "M5.6 migration preflight failed: duplicate normalized DOI "
                    f"'{normalized_doi}' found for tenant {pub.tenant_id}."
                )

    patent_counts: Counter[tuple[Any, str, str]] = Counter()
    for patent in Patent.objects.all().only(
        "id", "tenant_id", "jurisdiction", "application_number"
    ):
        patent_key = (
            patent.tenant_id,
            (patent.jurisdiction or "").strip().upper(),
            (patent.application_number or "").strip().upper(),
        )
        patent_counts[patent_key] += 1
        if patent_counts[patent_key] > 1:
            raise ValueError(
                "M5.6 migration preflight failed: duplicate normalized patent "
                f"({patent_key[1]}, {patent_key[2]}) found "
                f"for tenant {patent.tenant_id}."
            )

    corr_counts: Counter[tuple[Any, Any]] = Counter()
    member_counts: Counter[tuple[Any, Any, Any]] = Counter()
    student_counts: Counter[tuple[Any, Any, Any]] = Counter()
    for author in PublicationAuthor.objects.all().only(
        "id",
        "tenant_id",
        "publication_id",
        "membership_id",
        "student_profile_id",
        "external_author_name",
        "is_corresponding",
    ):
        has_member = author.membership_id is not None
        has_student = author.student_profile_id is not None
        ext = author.external_author_name or ""
        valid_xor = (
            (has_member and not has_student and ext == "")
            or (has_student and not has_member and ext == "")
            or (not has_member and not has_student and ext.strip() != "")
        )
        if not valid_xor:
            raise ValueError(
                "M5.6 migration preflight failed: publication_author "
                f"{author.id} violates strict 3-way identity XOR."
            )
        if author.is_corresponding:
            corr_key = (author.tenant_id, author.publication_id)
            corr_counts[corr_key] += 1
            if corr_counts[corr_key] > 1:
                raise ValueError(
                    "M5.6 migration preflight failed: multiple corresponding authors "
                    f"found for publication {author.publication_id} "
                    f"in tenant {author.tenant_id}."
                )
        if has_member:
            m_key = (author.tenant_id, author.publication_id, author.membership_id)
            member_counts[m_key] += 1
            if member_counts[m_key] > 1:
                raise ValueError(
                    "M5.6 migration preflight failed: duplicate membership author "
                    f"{author.membership_id} found for publication "
                    f"{author.publication_id} in tenant {author.tenant_id}."
                )
        if has_student:
            s_key = (
                author.tenant_id,
                author.publication_id,
                author.student_profile_id,
            )
            student_counts[s_key] += 1
            if student_counts[s_key] > 1:
                raise ValueError(
                    "M5.6 migration preflight failed: duplicate student author "
                    f"{author.student_profile_id} found for publication "
                    f"{author.publication_id} in tenant {author.tenant_id}."
                )


def _verify_m56_migration_preflight(apps: Any, schema_editor: Any) -> None:
    """Run legacy-data preflight checks before adding M5.6 constraints."""
    connection = schema_editor.connection
    if connection.vendor == "postgresql":
        _preflight_postgresql(connection)
        return
    _preflight_orm(apps)


class Migration(migrations.Migration):
    """Add M5.6 provenance/audit fields, composite FKs, and natural-key constraints."""

    dependencies = [
        ("researchops", "0005_researchops_m52_case_insensitive_uniqueness"),
    ]

    operations = [
        migrations.RunPython(
            code=_verify_m56_migration_preflight,
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.AddField(
            model_name="innovationproject",
            name="updated_at",
            field=models.DateTimeField(auto_now=True),
        ),
        migrations.AddField(
            model_name="patent",
            name="created_by_membership_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="patent",
            name="updated_at",
            field=models.DateTimeField(auto_now=True),
        ),
        migrations.AddField(
            model_name="patent",
            name="verified_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="patent",
            name="verified_by_membership_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="prototyperecord",
            name="updated_at",
            field=models.DateTimeField(auto_now=True),
        ),
        migrations.AddField(
            model_name="publication",
            name="updated_at",
            field=models.DateTimeField(auto_now=True),
        ),
        migrations.AddField(
            model_name="publication",
            name="verified_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        composite_fk_runsql(
            table_name="patents",
            constraint_name="fk_patents_created_by",
            columns=("tenant_id", "created_by_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="RESTRICT",
        ),
        composite_fk_runsql(
            table_name="patents",
            constraint_name="fk_patents_verified_by",
            columns=("tenant_id", "verified_by_membership_id"),
            ref_table="memberships",
            ref_columns=("tenant_id", "id"),
            on_delete="SET NULL (verified_by_membership_id)",
        ),
        migrations.AddConstraint(
            model_name="patent",
            constraint=models.UniqueConstraint(
                models.F("tenant_id"),
                django.db.models.functions.text.Upper(
                    django.db.models.functions.text.Trim("jurisdiction")
                ),
                django.db.models.functions.text.Upper(
                    django.db.models.functions.text.Trim("application_number")
                ),
                name="uq_patents_tenant_jur_app_num",
            ),
        ),
        migrations.AddConstraint(
            model_name="publication",
            constraint=models.UniqueConstraint(
                models.F("tenant_id"),
                django.db.models.functions.text.Lower(
                    django.db.models.functions.text.Trim("doi")
                ),
                condition=models.Q(
                    django.db.models.lookups.Exact(
                        django.db.models.functions.text.Trim("doi"),
                        models.Value(""),
                    ),
                    _negated=True,
                ),
                name="uq_publications_tenant_doi_lower",
            ),
        ),
        migrations.AddConstraint(
            model_name="publication",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("publication_year__gte", 1900),
                    ("publication_year__lte", 2100),
                ),
                name="chk_publications_year_bounds",
            ),
        ),
        migrations.AddConstraint(
            model_name="publicationauthor",
            constraint=models.UniqueConstraint(
                condition=models.Q(("membership_id__isnull", False)),
                fields=("tenant_id", "publication_id", "membership_id"),
                name="uq_pub_authors_member",
            ),
        ),
        migrations.AddConstraint(
            model_name="publicationauthor",
            constraint=models.UniqueConstraint(
                condition=models.Q(("student_profile_id__isnull", False)),
                fields=("tenant_id", "publication_id", "student_profile_id"),
                name="uq_pub_authors_student",
            ),
        ),
        migrations.AddConstraint(
            model_name="publicationauthor",
            constraint=models.UniqueConstraint(
                condition=models.Q(("is_corresponding", True)),
                fields=("tenant_id", "publication_id"),
                name="uq_pub_authors_corresponding",
            ),
        ),
        migrations.AddConstraint(
            model_name="publicationauthor",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("external_author_name", ""),
                        ("membership_id__isnull", False),
                        ("student_profile_id__isnull", True),
                    ),
                    models.Q(
                        ("external_author_name", ""),
                        ("membership_id__isnull", True),
                        ("student_profile_id__isnull", False),
                    ),
                    models.Q(
                        ("membership_id__isnull", True),
                        ("student_profile_id__isnull", True),
                        models.Q(
                            django.db.models.lookups.Exact(
                                django.db.models.functions.text.Trim(
                                    "external_author_name"
                                ),
                                models.Value(""),
                            ),
                            _negated=True,
                        ),
                    ),
                    _connector="OR",
                ),
                name="chk_pub_authors_exact_one_identity",
            ),
        ),
    ]

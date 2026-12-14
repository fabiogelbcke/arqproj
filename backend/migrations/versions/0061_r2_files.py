"""The file tables for offices on R2 (A50; schema approved by Fabio, 14 Dec 2026).

- `file_sections`: the one level of sections inside a stage.
- `files`: one row per file (a project's, a cover, a logo, a portfolio photo or
  video), its name, place, hidden and archived state.
- `file_versions`: one row per version, one object in R2 each, keyed
  `t/<tenant id>/v/<version id>` (a check holds every row to it).
- `file_comparisons`: before-and-after pairs (A46), with the title and labels
  that Drive keeps in the names.
- `tenants.file_store` (`drive` until the office's switch) and
  `tenants.drive_backup` (the first days' copy into Drive), set by operators.
- `project_stages` gains unique (tenant_id, id) and (project_id, id), which the
  new tables' foreign keys name.

Every office stays on `drive`, so nothing reads or writes these tables yet. The
app never deletes their rows (nothing is deleted, A31); operators delete an
office's, as for every office table.

Revision: 0061
Previous: 0060
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0061"
down_revision: str | None = "0060"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("file_sections", "files", "file_versions", "file_comparisons")


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "tenant_id", sa.Uuid(), server_default=sa.text("current_tenant_id()"), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_project_stages_project_id_id", "project_stages", ["project_id", "id"]
    )
    op.create_unique_constraint(
        "uq_project_stages_tenant_id_id", "project_stages", ["tenant_id", "id"]
    )

    op.create_table(
        "file_sections",
        sa.Column("stage_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "length(btrim(name)) BETWEEN 1 AND 80", name=op.f("ck_file_sections_name_length")
        ),
        sa.CheckConstraint("position >= 1", name=op.f("ck_file_sections_position_positive")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "stage_id"],
            ["project_stages.tenant_id", "project_stages.id"],
            name="fk_file_sections_stage",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_file_sections_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_file_sections")),
        sa.UniqueConstraint("stage_id", "id", name="uq_file_sections_stage_id_id"),
        sa.UniqueConstraint(
            "stage_id",
            "position",
            deferrable=True,
            initially="DEFERRED",
            name="uq_file_sections_stage_id_position",
        ),
    )
    op.create_index(op.f("ix_file_sections_tenant_id"), "file_sections", ["tenant_id"])
    op.create_index(
        "uq_file_sections_shown_name",
        "file_sections",
        ["stage_id", "name"],
        unique=True,
        postgresql_where=sa.text("hidden_at IS NULL"),
    )

    op.create_table(
        "files",
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("stage_id", sa.Uuid(), nullable=True),
        sa.Column("section_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("extension", sa.Text(), nullable=False),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "CASE purpose"
            " WHEN 'project' THEN project_id IS NOT NULL AND stage_id IS NOT NULL"
            " WHEN 'cover' THEN project_id IS NOT NULL AND stage_id IS NULL"
            " ELSE project_id IS NULL AND stage_id IS NULL END",
            name=op.f("ck_files_place_matches_purpose"),
        ),
        sa.CheckConstraint(
            "extension ~ '^[a-z0-9]{0,16}$'", name=op.f("ck_files_extension_format")
        ),
        sa.CheckConstraint(
            "purpose IN ('project', 'cover', 'logo', 'portfolio')",
            name=op.f("ck_files_purpose_known"),
        ),
        sa.CheckConstraint(
            "length(btrim(name)) BETWEEN 1 AND 200", name=op.f("ck_files_name_length")
        ),
        sa.CheckConstraint(
            "section_id IS NULL OR stage_id IS NOT NULL", name=op.f("ck_files_section_in_stage")
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "stage_id"],
            ["project_stages.project_id", "project_stages.id"],
            name="fk_files_stage",
            initially="DEFERRED",
            deferrable=True,
        ),
        sa.ForeignKeyConstraint(
            ["stage_id", "section_id"],
            ["file_sections.stage_id", "file_sections.id"],
            name="fk_files_section",
            initially="DEFERRED",
            deferrable=True,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["users.tenant_id", "users.id"],
            name="fk_files_created_by",
            ondelete="SET NULL (created_by)",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="fk_files_project",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_files_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_files")),
        sa.UniqueConstraint("tenant_id", "id", "stage_id", name="uq_files_tenant_id_id_stage_id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_files_tenant_id_id"),
    )
    op.create_index("ix_files_project_id_stage_id", "files", ["project_id", "stage_id"])
    op.create_index(op.f("ix_files_tenant_id"), "files", ["tenant_id"])
    op.create_index(
        "uq_files_name_in_place",
        "files",
        ["stage_id", "section_id", "name", "extension"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL AND stage_id IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )

    op.create_table(
        "file_comparisons",
        sa.Column("stage_id", sa.Uuid(), nullable=False),
        sa.Column("before_file_id", sa.Uuid(), nullable=False),
        sa.Column("after_file_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("before_label", sa.Text(), nullable=True),
        sa.Column("after_label", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "tenant_id", sa.Uuid(), server_default=sa.text("current_tenant_id()"), nullable=False
        ),
        sa.CheckConstraint(
            "before_file_id <> after_file_id", name=op.f("ck_file_comparisons_two_files")
        ),
        sa.CheckConstraint(
            "length(btrim(title)) BETWEEN 1 AND 120", name=op.f("ck_file_comparisons_title_length")
        ),
        sa.CheckConstraint(
            "before_label IS NULL OR length(btrim(before_label)) BETWEEN 1 AND 40",
            name=op.f("ck_file_comparisons_before_label_length"),
        ),
        sa.CheckConstraint(
            "after_label IS NULL OR length(btrim(after_label)) BETWEEN 1 AND 40",
            name=op.f("ck_file_comparisons_after_label_length"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "after_file_id", "stage_id"],
            ["files.tenant_id", "files.id", "files.stage_id"],
            name="fk_file_comparisons_after",
            ondelete="CASCADE",
            initially="DEFERRED",
            deferrable=True,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "before_file_id", "stage_id"],
            ["files.tenant_id", "files.id", "files.stage_id"],
            name="fk_file_comparisons_before",
            ondelete="CASCADE",
            initially="DEFERRED",
            deferrable=True,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_file_comparisons_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_file_comparisons")),
        sa.UniqueConstraint("after_file_id", name="uq_file_comparisons_after_file_id"),
        sa.UniqueConstraint("before_file_id", name="uq_file_comparisons_before_file_id"),
    )
    op.create_index(op.f("ix_file_comparisons_tenant_id"), "file_comparisons", ["tenant_id"])

    op.create_table(
        "file_versions",
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("drive_id", sa.Text(), nullable=True),
        sa.Column("drive_synced_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "object_key = 't/' || tenant_id::text || '/v/' || id::text",
            name=op.f("ck_file_versions_object_key_format"),
        ),
        sa.CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_file_versions_sha256_format")
        ),
        sa.CheckConstraint(
            "length(btrim(content_type)) > 0", name=op.f("ck_file_versions_content_type_not_blank")
        ),
        sa.CheckConstraint("number >= 1", name=op.f("ck_file_versions_number_positive")),
        sa.CheckConstraint("size >= 0", name=op.f("ck_file_versions_size_not_negative")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["users.tenant_id", "users.id"],
            name="fk_file_versions_created_by",
            ondelete="SET NULL (created_by)",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "file_id"],
            ["files.tenant_id", "files.id"],
            name="fk_file_versions_file",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_file_versions_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_file_versions")),
        sa.UniqueConstraint("file_id", "number", name="uq_file_versions_file_id_number"),
        sa.UniqueConstraint("object_key", name="uq_file_versions_object_key"),
    )
    op.create_index(op.f("ix_file_versions_tenant_id"), "file_versions", ["tenant_id"])
    op.create_index(
        "uq_file_versions_drive_id",
        "file_versions",
        ["tenant_id", "drive_id"],
        unique=True,
        postgresql_where=sa.text("drive_id IS NOT NULL"),
    )

    op.add_column(
        "tenants",
        sa.Column("file_store", sa.Text(), server_default=sa.text("'drive'"), nullable=False),
    )
    op.add_column(
        "tenants",
        sa.Column("drive_backup", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_tenants_file_store_known"), "tenants", "file_store IN ('drive', 'r2')"
    )

    # Isolated per office, as every office table (0001's policy).
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = current_tenant_id()) "
            "WITH CHECK (tenant_id = current_tenant_id())"
        )
    for table in ("file_sections", "files", "file_versions"):
        op.execute(
            f"CREATE TRIGGER {table}_set_updated_at BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
        )
    # The app adds rows and changes them, never deletes one (A31); a version's
    # bytes and number never change, only what is learnt about it afterwards. A
    # comparison can be taken apart. Operators delete an office's rows.
    op.execute(
        """
        DO $$
        DECLARE app_role text := current_database() || '_app';
                operator_role text := current_database() || '_operator';
        BEGIN
            EXECUTE format('GRANT SELECT, INSERT, UPDATE ON file_sections, files TO %I',
                           app_role);
            EXECUTE format('GRANT SELECT, INSERT ON file_versions TO %I', app_role);
            EXECUTE format('GRANT UPDATE (sha256, ready_at, drive_id, drive_synced_at) '
                           'ON file_versions TO %I', app_role);
            EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON file_comparisons TO %I',
                           app_role);
            EXECUTE format('GRANT SELECT, DELETE ON file_sections, files, file_versions, '
                           'file_comparisons TO %I', operator_role);
            EXECUTE format('GRANT UPDATE (file_store, drive_backup) ON tenants TO %I',
                           operator_role);
        END $$
        """
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_tenants_file_store_known"), "tenants", type_="check")
    op.drop_column("tenants", "drive_backup")
    op.drop_column("tenants", "file_store")
    op.drop_table("file_versions")
    op.drop_table("file_comparisons")
    op.drop_table("files")
    op.drop_table("file_sections")
    op.drop_constraint("uq_project_stages_tenant_id_id", "project_stages", type_="unique")
    op.drop_constraint("uq_project_stages_project_id_id", "project_stages", type_="unique")

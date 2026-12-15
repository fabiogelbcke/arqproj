"""The file list for tenants whose files live in Unio's bucket (A50, plan section 15).

On Drive the folders are the file list (A10, A25); on the bucket these tables are: a
file's name, place, hidden and archived state live in its `files` row, its bytes
in one object per version, keyed by the tenant and the version's id only, so
renaming, hiding, archiving and moving never touch the bytes. Nothing here is
deleted by the app (A31): an archived file keeps its row and its objects.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.db.base import Base, IdMixin, TimestampsMixin
from backend.db.isolation import TenantOwned
from backend.db.types import TextEnum, enum_check
from backend.projects.models import _project_fk

SECTION_NAME_MAX = 80  # as a Drive section's (page_uploads.SECTION_NAME_MAX)
FILE_NAME_MAX = 200  # without the extension, as a Drive file's new name
EXTENSION_MAX = 16
COMPARISON_TITLE_MAX = 120  # as on Drive (documents.comparisons)
LABEL_MAX = 40


class FilePurpose(StrEnum):
    """What a file belongs to, so none is ever loose."""

    PROJECT = "project"  # in a project's stage, maybe in a section
    COVER = "cover"  # a project's cover image
    LOGO = "logo"  # one of the tenant's logos
    PORTFOLIO = "portfolio"  # a photo, video or poster of the tenant's portfolio


def _created_by_fk(table: str) -> ForeignKeyConstraint:
    # The account may be removed later; the file stays.
    return ForeignKeyConstraint(
        ["tenant_id", "created_by"],
        ["users.tenant_id", "users.id"],
        ondelete="SET NULL (created_by)",
        name=f"fk_{table}_created_by",
    )


class FileSection(IdMixin, TimestampsMixin, TenantOwned, Base):
    """The one level of sections inside a stage (a Drive stage's subfolders)."""

    __tablename__ = "file_sections"
    __table_args__ = (
        # A stage with sections stays until they are dealt with: removing it is
        # refused rather than losing them.
        ForeignKeyConstraint(
            ["tenant_id", "stage_id"],
            ["project_stages.tenant_id", "project_stages.id"],
            name="fk_file_sections_stage",
        ),
        # Lets a file name its section only together with that section's stage.
        UniqueConstraint("stage_id", "id", name="uq_file_sections_stage_id_id"),
        # Deferred, so reordering can swap positions inside one transaction.
        UniqueConstraint(
            "stage_id",
            "position",
            name="uq_file_sections_stage_id_position",
            deferrable=True,
            initially="DEFERRED",
        ),
        # Among the sections shown: a hidden one's name can be used again, as on
        # Drive, where hiding moved it into `_arquivados`.
        Index(
            "uq_file_sections_shown_name",
            "stage_id",
            "name",
            unique=True,
            postgresql_where=text("hidden_at IS NULL"),
        ),
        CheckConstraint("position >= 1", name="position_positive"),
        CheckConstraint(
            f"length(btrim(name)) BETWEEN 1 AND {SECTION_NAME_MAX}", name="name_length"
        ),
    )

    stage_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column()
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class File(IdMixin, TimestampsMixin, TenantOwned, Base):
    """One file, whatever its number of versions. Its name, place and state are
    here; renaming, hiding, archiving or moving it changes this row only."""

    __tablename__ = "files"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_files_tenant_id_id"),
        # Lets a comparison name both its files together with their stage.
        UniqueConstraint("tenant_id", "id", "stage_id", name="uq_files_tenant_id_id_stage_id"),
        _project_fk("files"),
        # The stage is one of the file's project's. A stage with files stays
        # until they are dealt with: removing it is refused rather than losing
        # them. Deferred, so a comparison's two files and the comparison can
        # move to another stage in one transaction.
        ForeignKeyConstraint(
            ["project_id", "stage_id"],
            ["project_stages.project_id", "project_stages.id"],
            name="fk_files_stage",
            deferrable=True,
            initially="DEFERRED",
        ),
        # The section is one of the file's stage's.
        ForeignKeyConstraint(
            ["stage_id", "section_id"],
            ["file_sections.stage_id", "file_sections.id"],
            name="fk_files_section",
            deferrable=True,
            initially="DEFERRED",
        ),
        _created_by_fk("files"),
        enum_check("purpose", FilePurpose),
        # A project file sits in a stage; a cover belongs to a project and no
        # stage; logos and portfolio media belong to the tenant alone.
        CheckConstraint(
            "CASE purpose"
            " WHEN 'project' THEN project_id IS NOT NULL AND stage_id IS NOT NULL"
            " WHEN 'cover' THEN project_id IS NOT NULL AND stage_id IS NULL"
            " ELSE project_id IS NULL AND stage_id IS NULL END",
            name="place_matches_purpose",
        ),
        CheckConstraint("section_id IS NULL OR stage_id IS NOT NULL", name="section_in_stage"),
        CheckConstraint(f"length(btrim(name)) BETWEEN 1 AND {FILE_NAME_MAX}", name="name_length"),
        # Lowercase, without the dot; empty for a name without one.
        CheckConstraint(f"extension ~ '^[a-z0-9]{{0,{EXTENSION_MAX}}}$'", name="extension_format"),
        # Two "Planta.pdf" never sit side by side in one stage and section
        # (`Planta.dwg` beside it is another file, as on Drive). Archived files
        # are out of the way, so their names can be used again.
        Index(
            "uq_files_name_in_place",
            "stage_id",
            "section_id",
            "name",
            "extension",
            unique=True,
            postgresql_where=text("archived_at IS NULL AND stage_id IS NOT NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_files_project_id_stage_id", "project_id", "stage_id"),
    )

    purpose: Mapped[FilePurpose] = mapped_column(TextEnum(FilePurpose))
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    stage_id: Mapped[uuid.UUID | None] = mapped_column()
    section_id: Mapped[uuid.UUID | None] = mapped_column()
    name: Mapped[str] = mapped_column(Text)  # as shown, without the extension
    extension: Mapped[str] = mapped_column(Text)
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # from clients
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Null for files the migration brought over from Drive.
    created_by: Mapped[uuid.UUID | None] = mapped_column()


class FileVersion(IdMixin, TimestampsMixin, TenantOwned, Base):
    """One version of a file: one object in the bucket. The current version is the
    highest number that is ready. Its bytes never change once ready."""

    __tablename__ = "file_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "file_id"],
            ["files.tenant_id", "files.id"],
            ondelete="CASCADE",
            name="fk_file_versions_file",
        ),
        _created_by_fk("file_versions"),
        UniqueConstraint("file_id", "number", name="uq_file_versions_file_id_number"),
        UniqueConstraint("object_key", name="uq_file_versions_object_key"),
        # The migration finds what it already copied by the Drive file's id.
        Index(
            "uq_file_versions_drive_id",
            "tenant_id",
            "drive_id",
            unique=True,
            postgresql_where=text("drive_id IS NOT NULL"),
        ),
        CheckConstraint("number >= 1", name="number_positive"),
        # The key is made only from the tenant and the version (A50): never from
        # a name or a path a browser sent.
        CheckConstraint(
            "object_key = 't/' || tenant_id::text || '/v/' || id::text", name="object_key_format"
        ),
        CheckConstraint("size >= 0", name="size_not_negative"),
        CheckConstraint("length(btrim(content_type)) > 0", name="content_type_not_blank"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
    )

    file_id: Mapped[uuid.UUID] = mapped_column()
    number: Mapped[int] = mapped_column()
    object_key: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(BigInteger)  # bytes
    content_type: Mapped[str] = mapped_column(Text)
    # Computed by the migration as it copies, and for an upload when its
    # thumbnail is made (the server never pulls a file only to check it).
    sha256: Mapped[str | None] = mapped_column(Text)
    # Null while the browser uploads: pages show ready versions only.
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column()
    # The Drive file it came from, or the first days' backup's copy of it.
    drive_id: Mapped[str | None] = mapped_column(Text)
    # When the first days' backup copied it into the tenant's Drive.
    drive_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FileComparison(IdMixin, TimestampsMixin, TenantOwned, Base):
    """A before-and-after pair (A46): two files of one stage, shown as one card
    with a slider. On Drive the pair comes from "(antes)" and "(depois)" in names."""

    __tablename__ = "file_comparisons"
    __table_args__ = (
        # Both files are the tenant's and in the comparison's stage (a foreign key
        # is checked across tenants, so the tenant is part of it). Deferred, so
        # the three rows can move to another stage in one transaction.
        ForeignKeyConstraint(
            ["tenant_id", "before_file_id", "stage_id"],
            ["files.tenant_id", "files.id", "files.stage_id"],
            ondelete="CASCADE",
            name="fk_file_comparisons_before",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "after_file_id", "stage_id"],
            ["files.tenant_id", "files.id", "files.stage_id"],
            ondelete="CASCADE",
            name="fk_file_comparisons_after",
            deferrable=True,
            initially="DEFERRED",
        ),
        # A file is the before of one pair at most, and the after of one.
        UniqueConstraint("before_file_id", name="uq_file_comparisons_before_file_id"),
        UniqueConstraint("after_file_id", name="uq_file_comparisons_after_file_id"),
        CheckConstraint("before_file_id <> after_file_id", name="two_files"),
        CheckConstraint(
            f"length(btrim(title)) BETWEEN 1 AND {COMPARISON_TITLE_MAX}", name="title_length"
        ),
        CheckConstraint(
            f"before_label IS NULL OR length(btrim(before_label)) BETWEEN 1 AND {LABEL_MAX}",
            name="before_label_length",
        ),
        CheckConstraint(
            f"after_label IS NULL OR length(btrim(after_label)) BETWEEN 1 AND {LABEL_MAX}",
            name="after_label_length",
        ),
    )

    stage_id: Mapped[uuid.UUID] = mapped_column()
    before_file_id: Mapped[uuid.UUID] = mapped_column()
    after_file_id: Mapped[uuid.UUID] = mapped_column()
    # On Drive these are in the names: `Cozinha (antes - Projeto).jpg` is the
    # comparison "Cozinha", its before side labelled "Projeto" ("Antes" if none).
    title: Mapped[str] = mapped_column(Text)
    before_label: Mapped[str | None] = mapped_column(Text)
    after_label: Mapped[str | None] = mapped_column(Text)

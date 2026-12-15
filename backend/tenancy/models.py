"""Tenants (tenants) and the addresses they are reached on.

Each tenant has exactly one primary address: the one links and emails use. Other
addresses are aliases that redirect to it (an old domain after a rebrand, the
product subdomain next to a custom domain). `www.` is handled in code, not here.
"""

from __future__ import annotations

import uuid
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db.base import Base, CreatedAtMixin, IdMixin, TimestampsMixin
from backend.db.types import TextEnum, enum_check


class TenantStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class Feature(StrEnum):
    """Work merged but switched on only for some offices, from the operator
    dashboard (A40): staging and main deploy it switched off for everyone else.
    Remove a feature from here once every office has it."""

    PROJECT_MEMBERS = "project_members"  # who works on each project (A41)
    COVER_BAND = "cover_band"  # the project page opens on a band made from its cover
    WHATSAPP_UPDATES = "whatsapp_updates"  # client updates by WhatsApp too (A47)


class FileStore(StrEnum):
    """Where a tenant's files live (A50). Each tenant stays on Drive until its
    own switch evening; an operator flips it."""

    DRIVE = "drive"  # its Google Drive folder, listed live (A10)
    BUCKET = "bucket"  # Unio's bucket (Google Cloud Storage), listed from the file tables


class Locale(StrEnum):
    """Languages the site's own text is translated into. Text an office writes
    itself is shown as written."""

    PT_BR = "pt-BR"
    EN = "en"


class Tenant(IdMixin, TimestampsMixin, Base):
    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint(r"slug ~ '^[a-z0-9]([a-z0-9-]*[a-z0-9])?$'", name="slug_format"),
        CheckConstraint("length(btrim(name)) > 0", name="name_not_blank"),
        enum_check("status", TenantStatus),
        enum_check("locale", Locale),
        enum_check("file_store", FileStore),
    )

    slug: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    locale: Mapped[Locale] = mapped_column(TextEnum(Locale), server_default=text("'pt-BR'"))
    timezone: Mapped[str] = mapped_column(Text, server_default=text("'America/Sao_Paulo'"))
    status: Mapped[TenantStatus] = mapped_column(
        TextEnum(TenantStatus), server_default=text("'active'")
    )
    # The features switched on for this office. No CHECK: a feature comes and goes
    # without a migration; one the code no longer knows is ignored.
    features: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    file_store: Mapped[FileStore] = mapped_column(
        TextEnum(FileStore), server_default=text("'drive'")
    )
    # For a few days after the tenant's switch to the bucket, new files and versions are
    # also copied into its Drive folder, as the way back (A50). Not a feature
    # tenants see: an operator turns it on and off.
    drive_backup: Mapped[bool] = mapped_column(server_default=text("false"))

    domains: Mapped[list[TenantDomain]] = relationship(back_populates="tenant")


class TenantDomain(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "tenant_domains"
    __table_args__ = (
        # Stored normalised, so lookups are exact: lowercase letters, digits, dots and
        # hyphens only; no scheme, port or trailing dot.
        CheckConstraint(r"hostname ~ '^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$'", name="hostname_format"),
        Index("ix_tenant_domains_tenant_id", "tenant_id"),
        # At most one primary address per tenant.
        Index(
            "uq_tenant_domains_one_primary",
            "tenant_id",
            unique=True,
            postgresql_where=text("is_primary"),
        ),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    # Unique across all tenants: one address can never point at two tenants.
    hostname: Mapped[str] = mapped_column(Text, unique=True)
    is_primary: Mapped[bool] = mapped_column(server_default=text("false"))

    tenant: Mapped[Tenant] = relationship(back_populates="domains")

"""Where a tenant's files live: `bucket`, not `r2` (A50; approved by Fabio, 14 Dec 2026).

Unio's bucket is Google Cloud Storage, not Cloudflare R2. The value names no
provider, so a later change of provider needs no schema change. No tenant has
switched yet, so no row holds `r2`; any that did is carried over.

Revision: 0062
Previous: 0061
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0062"
down_revision: str | None = "0061"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_tenants_file_store_known"), "tenants", type_="check")
    op.execute("UPDATE tenants SET file_store = 'bucket' WHERE file_store = 'r2'")
    op.create_check_constraint(
        op.f("ck_tenants_file_store_known"), "tenants", "file_store IN ('drive', 'bucket')"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_tenants_file_store_known"), "tenants", type_="check")
    op.execute("UPDATE tenants SET file_store = 'r2' WHERE file_store = 'bucket'")
    op.create_check_constraint(
        op.f("ck_tenants_file_store_known"), "tenants", "file_store IN ('drive', 'r2')"
    )

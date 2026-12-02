"""Archived proposals (A42; schema change approved by Fabio, 2 Dec 2026).

`projects.proposal_archived_at`: when its proposal was put away under
"Arquivadas" in the Propostas tab, apart from accepting or declining it. While
set on a proposal not accepted, its page answers "not found" to clients. Null
for every existing row. The app may change it (column grant), as with the
project's other columns.

Revision: 0060
Previous: 0059
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0060"
down_revision: str | None = "0059"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects", sa.Column("proposal_archived_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(
        """
        DO $$
        BEGIN
            EXECUTE format('GRANT UPDATE (proposal_archived_at) ON projects TO %I',
                           current_database() || '_app');
        END $$
        """
    )


def downgrade() -> None:
    # Dropping the column drops its grant with it.
    op.drop_column("projects", "proposal_archived_at")

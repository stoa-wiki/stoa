"""add claims.superseded_by — knowledge-decision attribution

Revision ID: 0032
Revises: 0031
Create Date: 2026-08-11
"""
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: fresh DBs get the column from Base.metadata.create_all() (model declares it).
    op.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS superseded_by UUID "
               "REFERENCES claims(id) ON DELETE SET NULL")


def downgrade() -> None:
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS superseded_by")

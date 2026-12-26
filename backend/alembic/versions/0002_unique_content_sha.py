"""Make exact image deduplication safe during concurrent registrations.

Revision ID: 0002_unique_content_sha
Revises: 0001_initial
"""
from alembic import op

revision = "0002_unique_content_sha"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint("uq_contents_sha256", "contents", ["sha256"])


def downgrade():
    op.drop_constraint("uq_contents_sha256", "contents", type_="unique")

"""Add a short unique ID carried by protected image watermarks.

Revision ID: 0003_watermark_id
Revises: 0002_unique_content_sha
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_watermark_id"
down_revision = "0002_unique_content_sha"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("contents", sa.Column("watermark_id", sa.String(16), nullable=True))
    op.create_unique_constraint("uq_contents_watermark_id", "contents", ["watermark_id"])


def downgrade():
    op.drop_constraint("uq_contents_watermark_id", "contents", type_="unique")
    op.drop_column("contents", "watermark_id")

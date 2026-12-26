"""Initial MediaTrust schema.

Revision ID: 0001_initial
Revises:
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from pgvector.sqlalchemy import Vector

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # Create the PostgreSQL enum explicitly below; suppress SQLAlchemy's
    # automatic table-level CREATE TYPE to avoid creating it twice.
    role = postgresql.ENUM("user", "admin", name="user_role", create_type=False)
    role.create(op.get_bind(), checkfirst=True)
    op.create_table("users", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("email", sa.String(320), nullable=False), sa.Column("password_hash", sa.String(255), nullable=False), sa.Column("role", role, nullable=False), sa.Column("is_active", sa.Boolean(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_table("contents", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("title", sa.String(250), nullable=False), sa.Column("declared_author", sa.String(250)), sa.Column("description", sa.Text()), sa.Column("license", sa.String(120)), sa.Column("declared_creation_date", sa.DateTime(timezone=True)), sa.Column("original_path", sa.String(1024), nullable=False), sa.Column("protected_path", sa.String(1024)), sa.Column("sha256", sa.String(64), nullable=False), sa.Column("protected_sha256", sa.String(64)), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index("ix_contents_owner_id", "contents", ["owner_id"]); op.create_index("ix_contents_sha256", "contents", ["sha256"])
    op.create_table("fingerprints", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("content_id", sa.Uuid(), sa.ForeignKey("contents.id", ondelete="CASCADE"), nullable=False), sa.Column("phash", sa.String(64), nullable=False), sa.Column("dhash", sa.String(64), nullable=False), sa.UniqueConstraint("content_id", name="uq_fingerprint_content")); op.create_index("ix_fingerprints_content_id", "fingerprints", ["content_id"])
    op.create_table("embeddings", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("content_id", sa.Uuid(), sa.ForeignKey("contents.id", ondelete="CASCADE"), nullable=False, unique=True), sa.Column("vector", Vector(2048), nullable=False))
    op.create_table("manifests", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("content_id", sa.Uuid(), sa.ForeignKey("contents.id", ondelete="CASCADE"), nullable=False, unique=True), sa.Column("canonical_json", sa.JSON(), nullable=False), sa.Column("signature", sa.LargeBinary(), nullable=False), sa.Column("public_key", sa.LargeBinary(), nullable=False))
    op.create_table("registry_entries", sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True), sa.Column("content_id", sa.Uuid(), sa.ForeignKey("contents.id", ondelete="RESTRICT"), nullable=False, unique=True), sa.Column("entry_hash", sa.String(64), nullable=False, unique=True), sa.Column("previous_hash", sa.String(64)), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_table("verifications", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")), sa.Column("matched_content_id", sa.Uuid(), sa.ForeignKey("contents.id", ondelete="SET NULL")), sa.Column("verdict", sa.String(32), nullable=False), sa.Column("result", sa.JSON(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)); op.create_index("ix_verifications_user_id", "verifications", ["user_id"])


def downgrade():
    for table in ("verifications", "registry_entries", "manifests", "embeddings", "fingerprints", "contents", "users"):
        op.drop_table(table)
    sa.Enum(name="user_role").drop(op.get_bind(), checkfirst=True)

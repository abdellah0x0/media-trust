from alembic import op
import sqlalchemy as sa

revision = "0004_hnsw_embedding_index"
down_revision = "0003_watermark_id"
branch_labels = None
depends_on = None

INDEX = "ix_embeddings_vector_hnsw"


def _pgvector_version(bind) -> tuple[int, ...]:
    raw = bind.execute(sa.text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar() or "0"
    return tuple(int(part) for part in raw.split(".") if part.isdigit())


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    if _pgvector_version(bind) < (0, 7):
        print("pgvector < 0.7: index HNSW non créé (halfvec indisponible), recherche exacte conservée.")
        return
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {INDEX} ON embeddings "
        "USING hnsw ((vector::halfvec(2048)) halfvec_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"DROP INDEX IF EXISTS {INDEX}")

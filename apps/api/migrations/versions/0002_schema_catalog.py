"""Schema catalog tables (tables, columns, foreign keys) with pgvector embeddings.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DIM = 768  # nomic-embed-text


def _common() -> list[sa.Column[object]]:
    return [
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(DIM), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "catalog_tables",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False, unique=True),
        sa.Column("description", sa.Text(), nullable=True),
        *_common(),
    )
    op.create_table(
        "catalog_columns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "table_id",
            sa.Integer(),
            sa.ForeignKey("catalog_tables.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("data_type", sa.Text(), nullable=False),
        sa.Column("is_nullable", sa.Boolean(), nullable=False),
        sa.Column("is_primary_key", sa.Boolean(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("sample_values", sa.ARRAY(sa.Text()), nullable=False),
        *_common(),
        sa.UniqueConstraint("table_id", "name"),
    )
    op.create_table(
        "catalog_foreign_keys",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "table_id",
            sa.Integer(),
            sa.ForeignKey("catalog_tables.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("source_columns", sa.ARRAY(sa.Text()), nullable=False),
        sa.Column("target_table", sa.Text(), nullable=False),
        sa.Column("target_columns", sa.ARRAY(sa.Text()), nullable=False),
        sa.UniqueConstraint("table_id", "name"),
    )
    # Approximate nearest-neighbour search by cosine distance (used by schema retrieval, T07).
    for table in ("catalog_tables", "catalog_columns"):
        op.create_index(
            f"ix_{table}_embedding",
            table,
            ["embedding"],
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        )


def downgrade() -> None:
    op.drop_table("catalog_foreign_keys")
    op.drop_table("catalog_columns")
    op.drop_table("catalog_tables")

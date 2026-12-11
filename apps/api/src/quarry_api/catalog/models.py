"""App DB tables holding the schema catalog of the analytics DB (one row per table/column/FK)."""

from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import ARRAY, DateTime, ForeignKey, Index, Text, UniqueConstraint, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from quarry_api.providers.embeddings import EMBEDDING_DIM


class Base(DeclarativeBase):
    pass


def _hnsw_index(table: str) -> Index:
    """Approximate nearest-neighbour index by cosine distance (used by schema retrieval, T07)."""
    return Index(
        f"ix_{table}_embedding",
        "embedding",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


class CatalogTable(Base):
    __tablename__ = "catalog_tables"
    __table_args__ = (_hnsw_index("catalog_tables"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    # `document` is the text that was embedded; `content_hash` covers it plus the embedding model,
    # so a refresh only re-embeds rows whose content or model changed.
    document: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    columns: Mapped[list["CatalogColumn"]] = relationship(
        back_populates="table", cascade="all, delete-orphan", order_by="CatalogColumn.position"
    )
    foreign_keys: Mapped[list["CatalogForeignKey"]] = relationship(
        cascade="all, delete-orphan", order_by="CatalogForeignKey.name"
    )


class CatalogColumn(Base):
    __tablename__ = "catalog_columns"
    __table_args__ = (UniqueConstraint("table_id", "name"), _hnsw_index("catalog_columns"))

    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("catalog_tables.id", ondelete="CASCADE"))
    position: Mapped[int]
    name: Mapped[str] = mapped_column(Text)
    data_type: Mapped[str] = mapped_column(Text)
    is_nullable: Mapped[bool]
    is_primary_key: Mapped[bool]
    description: Mapped[str | None] = mapped_column(Text)
    sample_values: Mapped[list[str]] = mapped_column(ARRAY(Text))
    document: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    table: Mapped[CatalogTable] = relationship(back_populates="columns")


class CatalogForeignKey(Base):
    __tablename__ = "catalog_foreign_keys"
    __table_args__ = (UniqueConstraint("table_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("catalog_tables.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    source_columns: Mapped[list[str]] = mapped_column(ARRAY(Text))
    target_table: Mapped[str] = mapped_column(Text)
    target_columns: Mapped[list[str]] = mapped_column(ARRAY(Text))

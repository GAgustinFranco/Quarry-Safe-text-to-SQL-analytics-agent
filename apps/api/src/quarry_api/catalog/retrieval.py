"""Hybrid schema retrieval: pick the tables/columns a question needs from the schema catalog.

Two rankers run over the same documents (one per table and per column, built by `refresh`):
- vector: cosine similarity between the question embedding and each document embedding;
- keyword: BM25 over normalized tokens (identifier parts, crude singular forms).
They are merged with Reciprocal Rank Fusion (RRF), which needs no score calibration between them.
A table scores the best of its own document and its columns. The top tables are then expanded with
their FK neighbours (one hop) so the SQL generator has every join it may need.

The catalog has tens of rows, so ranking runs in memory on a snapshot loaded once; the pgvector
columns (and their HNSW indexes) store the vectors and are ready for a larger schema.
"""

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from quarry_api.catalog.introspect import ForeignKeyInfo, TableInfo
from quarry_api.catalog.models import CatalogTable
from quarry_api.catalog.refresh import column_document, content_hash, table_document
from quarry_api.providers.embeddings import Embedder

RRF_K = 60
DEFAULT_TOP_TABLES = 2
DEFAULT_MAX_TABLES = 4
DEFAULT_MAX_COLUMNS = 8

_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS_TEXT = (
    "a an and are as at be by did do does for from has have how i in is it many me much of on or"
    " per show that the their there this to was were what when which who with"
)
_STOPWORDS = frozenset(_STOPWORDS_TEXT.split())


class CatalogError(RuntimeError):
    """The stored catalog cannot be used (empty, or embedded with another model)."""


@dataclass(frozen=True)
class ColumnEntry:
    table: str
    name: str
    data_type: str
    is_primary_key: bool
    description: str | None
    sample_values: tuple[str, ...]
    document: str
    embedding: tuple[float, ...]


@dataclass(frozen=True)
class TableEntry:
    name: str
    description: str | None
    document: str
    embedding: tuple[float, ...]
    columns: tuple[ColumnEntry, ...]
    foreign_keys: tuple[ForeignKeyInfo, ...] = ()


@dataclass(frozen=True)
class SchemaCatalog:
    tables: tuple[TableEntry, ...]

    def table(self, name: str) -> TableEntry:
        return next(t for t in self.tables if t.name == name)


@dataclass(frozen=True)
class RetrievedColumn:
    name: str
    data_type: str
    is_primary_key: bool
    description: str | None
    sample_values: tuple[str, ...]
    score: float


@dataclass(frozen=True)
class RetrievedTable:
    name: str
    description: str | None
    score: float
    via_fk: bool  # added only because it joins a matched table
    columns: tuple[RetrievedColumn, ...]


@dataclass(frozen=True)
class RetrievedSchema:
    tables: tuple[RetrievedTable, ...]
    joins: tuple[ForeignKeyInfo, ...] = field(default=())

    @property
    def table_names(self) -> frozenset[str]:
        return frozenset(t.name for t in self.tables)

    @property
    def column_names(self) -> frozenset[str]:
        return frozenset(f"{t.name}.{c.name}" for t in self.tables for c in t.columns)

    def render(self) -> str:
        """Compact schema text for the SQL-generation prompt. Sample values are data, not orders."""
        lines: list[str] = []
        for table in self.tables:
            lines.append(
                f"TABLE {table.name}" + (f" -- {table.description}" if table.description else "")
            )
            for column in table.columns:
                parts = [f"  {column.name} {column.data_type}"]
                if column.is_primary_key:
                    parts.append("PK")
                if column.description:
                    parts.append(f"-- {column.description}")
                if column.sample_values:
                    parts.append("[values: " + ", ".join(column.sample_values) + "]")
                lines.append(" ".join(parts))
        if self.joins:
            lines.append("JOINS")
            for fk in self.joins:
                pairs = zip(fk.source_columns, fk.target_columns, strict=True)
                cond = " AND ".join(
                    f"{fk.source_table}.{s} = {fk.target_table}.{t}" for s, t in pairs
                )
                lines.append(f"  {cond}")
        return "\n".join(lines)


# --- building the catalog snapshot ----------------------------------------------------------------


async def load_catalog(session: AsyncSession, embedding_model: str) -> SchemaCatalog:
    """Load the stored catalog; fail if it was embedded with a different model than the query's."""
    rows = await session.scalars(
        select(CatalogTable)
        .options(selectinload(CatalogTable.columns), selectinload(CatalogTable.foreign_keys))
        .order_by(CatalogTable.name)
    )
    tables: list[TableEntry] = []
    for row in rows:
        if row.content_hash != content_hash(embedding_model, row.document):
            raise CatalogError(
                f"catalog was not embedded with {embedding_model!r}; run the catalog refresh"
            )
        columns = tuple(
            ColumnEntry(
                table=row.name,
                name=c.name,
                data_type=c.data_type,
                is_primary_key=c.is_primary_key,
                description=c.description,
                sample_values=tuple(c.sample_values),
                document=c.document,
                embedding=tuple(float(v) for v in c.embedding),
            )
            for c in row.columns
        )
        fks = tuple(
            ForeignKeyInfo(
                fk.name,
                row.name,
                tuple(fk.source_columns),
                fk.target_table,
                tuple(fk.target_columns),
            )
            for fk in row.foreign_keys
        )
        embedding = tuple(float(v) for v in row.embedding)
        tables.append(TableEntry(row.name, row.description, row.document, embedding, columns, fks))
    if not tables:
        raise CatalogError("schema catalog is empty; run the catalog refresh")
    return SchemaCatalog(tuple(tables))


async def build_catalog(snapshot: Sequence[TableInfo], embedder: Embedder) -> SchemaCatalog:
    """Embed a schema snapshot in memory (same documents as `refresh`); used by tests and evals."""
    documents: list[str] = []
    for info in snapshot:
        documents.append(table_document(info))
        documents.extend(column_document(info, column) for column in info.columns)
    vectors = iter(await embedder.embed(documents))
    docs = iter(documents)
    tables: list[TableEntry] = []
    for info in snapshot:
        table_doc, table_vec = next(docs), tuple(next(vectors))
        columns = tuple(
            ColumnEntry(
                table=info.name,
                name=c.name,
                data_type=c.data_type,
                is_primary_key=c.is_primary_key,
                description=c.description,
                sample_values=c.sample_values,
                document=next(docs),
                embedding=tuple(next(vectors)),
            )
            for c in info.columns
        )
        tables.append(
            TableEntry(
                info.name, info.description, table_doc, table_vec, columns, info.foreign_keys
            )
        )
    return SchemaCatalog(tuple(tables))


# --- ranking --------------------------------------------------------------------------------------


def tokenize(text: str) -> list[str]:
    """Lowercase word/identifier parts, stopwords dropped, plurals folded (orders -> order)."""
    tokens = []
    for token in _TOKEN.findall(text.lower()):
        if token in _STOPWORDS:
            continue
        if len(token) > 4 and token.endswith("ies"):
            token = token[:-3] + "y"
        elif len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
            token = token[:-1]
        tokens.append(token)
    return tokens


class Bm25:
    """Okapi BM25 over pre-tokenized documents."""

    def __init__(self, documents: Sequence[Sequence[str]], k1: float = 1.2, b: float = 0.75):
        self._k1, self._b = k1, b
        self._counts = [Counter(doc) for doc in documents]
        self._lengths = [len(doc) for doc in documents]
        self._avg = sum(self._lengths) / len(documents) if documents else 0.0
        df: Counter[str] = Counter(term for doc in self._counts for term in doc)
        n = len(documents)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: Sequence[str]) -> list[float]:
        terms = set(query)
        out = []
        for counts, length in zip(self._counts, self._lengths, strict=True):
            norm = self._k1 * (1 - self._b + self._b * length / self._avg) if self._avg else 0.0
            out.append(
                sum(
                    self._idf[t] * counts[t] * (self._k1 + 1) / (counts[t] + norm)
                    for t in terms
                    if t in counts
                )
            )
        return out


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def rrf(rankings: Sequence[Sequence[int]], size: int, k: int = RRF_K) -> list[float]:
    """Reciprocal Rank Fusion: each ranking (doc indexes, best first) adds 1 / (k + rank)."""
    fused = [0.0] * size
    for ranking in rankings:
        for rank, index in enumerate(ranking, start=1):
            fused[index] += 1.0 / (k + rank)
    return fused


class FullSchema:
    """Every table, column and join of the catalog, whatever the question (T21 ablation)."""

    def __init__(self, catalog: SchemaCatalog) -> None:
        fks = tuple(fk for table in catalog.tables for fk in table.foreign_keys)
        self._schema = RetrievedSchema(
            tuple(
                RetrievedTable(
                    t.name,
                    t.description,
                    1.0,
                    False,
                    tuple(
                        RetrievedColumn(
                            c.name,
                            c.data_type,
                            c.is_primary_key,
                            c.description,
                            c.sample_values,
                            1.0,
                        )
                        for c in t.columns
                    ),
                )
                for t in catalog.tables
            ),
            fks,
        )

    async def retrieve(self, question: str) -> RetrievedSchema:
        return self._schema


class SchemaRetriever:
    def __init__(
        self,
        catalog: SchemaCatalog,
        embedder: Embedder,
        *,
        top_tables: int = DEFAULT_TOP_TABLES,
        max_tables: int = DEFAULT_MAX_TABLES,
        max_columns: int = DEFAULT_MAX_COLUMNS,
    ):
        self.catalog = catalog
        self._embedder = embedder
        self._top_tables, self._max_tables, self._max_columns = top_tables, max_tables, max_columns
        # One flat list of documents: each table followed by its columns.
        self._owners: list[tuple[str, str | None]] = []
        docs: list[str] = []
        self._vectors: list[tuple[float, ...]] = []
        for table in catalog.tables:
            self._owners.append((table.name, None))
            docs.append(table.document)
            self._vectors.append(table.embedding)
            for column in table.columns:
                self._owners.append((table.name, column.name))
                docs.append(column.document)
                self._vectors.append(column.embedding)
        self._bm25 = Bm25([tokenize(doc) for doc in docs])

    async def retrieve(self, question: str) -> RetrievedSchema:
        (vector,) = await self._embedder.embed([question])
        return self.rank(question, vector)

    def scores(self, question: str, vector: Sequence[float]) -> dict[tuple[str, str | None], float]:
        """Fused score per document, keyed by (table, column-or-None)."""
        n = len(self._owners)
        similarity = [cosine(vector, v) for v in self._vectors]
        keyword = self._bm25.scores(tokenize(question))
        by_vector = sorted(range(n), key=lambda i: -similarity[i])
        by_keyword = sorted((i for i in range(n) if keyword[i] > 0), key=lambda i: -keyword[i])
        fused = rrf([by_vector, by_keyword], n)
        return {owner: fused[i] for i, owner in enumerate(self._owners)}

    def rank(self, question: str, vector: Sequence[float]) -> RetrievedSchema:
        scores = self.scores(question, vector)
        table_score = {
            t.name: max([scores[(t.name, None)]] + [scores[(t.name, c.name)] for c in t.columns])
            for t in self.catalog.tables
        }
        ordered = sorted(table_score, key=lambda name: (-table_score[name], name))
        matched = ordered[: self._top_tables]

        neighbours = {
            other
            for fk in self._all_fks()
            for name, other in (
                (fk.source_table, fk.target_table),
                (fk.target_table, fk.source_table),
            )
            if name in matched and other not in matched
        }
        expansion = [name for name in ordered if name in neighbours]
        selected = matched + expansion[: max(0, self._max_tables - len(matched))]

        joins = tuple(
            fk
            for fk in self._all_fks()
            if fk.source_table in selected and fk.target_table in selected
        )
        tables = tuple(
            self._pick_columns(name, scores, table_score[name], name not in matched, joins)
            for name in selected
        )
        return RetrievedSchema(tables, joins)

    def _all_fks(self) -> list[ForeignKeyInfo]:
        return [fk for table in self.catalog.tables for fk in table.foreign_keys]

    def _pick_columns(
        self,
        name: str,
        scores: dict[tuple[str, str | None], float],
        score: float,
        via_fk: bool,
        joins: Sequence[ForeignKeyInfo],
    ) -> RetrievedTable:
        table = self.catalog.table(name)
        keys = {c.name for c in table.columns if c.is_primary_key}
        for fk in joins:
            if fk.source_table == name:
                keys.update(fk.source_columns)
            if fk.target_table == name:
                keys.update(fk.target_columns)
        ranked = sorted(table.columns, key=lambda c: -scores[(name, c.name)])
        keep = keys | {c.name for c in ranked[: self._max_columns]}
        columns = tuple(
            RetrievedColumn(
                c.name,
                c.data_type,
                c.is_primary_key,
                c.description,
                c.sample_values,
                scores[(name, c.name)],
            )
            for c in table.columns
            if c.name in keep
        )
        return RetrievedTable(name, table.description, score, via_fk, columns)

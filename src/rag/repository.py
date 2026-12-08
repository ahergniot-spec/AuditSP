"""Couche de persistance et recherche du socle RAG Droit & Fiscalite.

Implemente un stockage SQL structure avec index plein texte FTS5 (BM25),
filtrage temporel (date de vigueur), filtrage par themes metier DSP et
Parent-Child Retrieval. L'interface Protocol permet d'ajouter ulterieurement
un backend PostgreSQL + pgvector sans modifier les appelants.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Protocol

from src.rag.models import (
    LegalChunk,
    LegalDocument,
    LegalTheme,
    SearchQuery,
    SearchResult,
    SourceType,
)

_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]+")
_EXACT_REF_RE = re.compile(
    r"\b(?:[LRD]\.?\s*\d+(?:-\d+)+|BOI(?:-[A-Z0-9]+)+)\b",
    re.IGNORECASE,
)


def _build_fts_match_expression(query_text: str) -> str:
    """Transforme une requete libre en expression FTS5 sure sans erreur de syntaxe.

    Extrait les jetons alphanumeriques et ajoute un boost de phrase exacte sur
    `article_number` lorsqu'une cote d'article (ex. 'L. 1224-1') ou une fiche
    BOFiP ('BOI-TVA-BASE-10-10-10') est citee, afin que l'article exact remonte
    toujours avant les articles qui se contentent de le mentionner.
    """
    tokens = _FTS_TOKEN_RE.findall(query_text)
    if not tokens:
        return ""

    clauses: list[str] = []
    for ref_match in _EXACT_REF_RE.finditer(query_text):
        ref_tokens = _FTS_TOKEN_RE.findall(ref_match.group(0))
        if ref_tokens:
            phrase = " ".join(ref_tokens)
            clauses.append(f'article_number:"{phrase}"')

    unique_tokens = list(dict.fromkeys(tokens))
    clauses.extend(f'"{token}"' for token in unique_tokens)
    return " OR ".join(dict.fromkeys(clauses))


class LegalCorpusRepository(Protocol):
    """Contrat abstrait d'acces au socle de connaissances Droit & Fiscalite."""

    def upsert_document(self, document: LegalDocument) -> None: ...

    def upsert_chunk(self, chunk: LegalChunk) -> None: ...

    def upsert_batch(
        self,
        documents: Sequence[LegalDocument],
        chunks: Sequence[LegalChunk],
    ) -> None: ...

    def get_document(self, doc_id: str) -> LegalDocument | None: ...

    def get_chunk(self, chunk_id: str) -> LegalChunk | None: ...

    def search(self, query: SearchQuery) -> list[SearchResult]: ...

    def count_stats(self) -> dict[str, int]: ...


class SQLiteLegalRepository:
    """Implementation SQLite + FTS5 (BM25) du socle RAG Droit & Fiscalite."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._init_schema()

    def close(self) -> None:
        """Ferme proprement la connexion SQLite."""
        self._conn.close()

    def __enter__(self) -> SQLiteLegalRepository:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS legal_documents (
                doc_id TEXT PRIMARY KEY,
                source_type TEXT NOT NULL,
                source_name TEXT NOT NULL,
                code_id TEXT,
                title TEXT NOT NULL,
                breadcrumb_json TEXT NOT NULL,
                full_text TEXT NOT NULL,
                themes_json TEXT NOT NULL,
                effective_from TEXT,
                effective_to TEXT,
                canonical_url TEXT,
                ingested_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS legal_chunks (
                chunk_id TEXT PRIMARY KEY,
                parent_doc_id TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_name TEXT NOT NULL,
                citation_label TEXT NOT NULL,
                article_number TEXT,
                text TEXT NOT NULL,
                cross_references_json TEXT NOT NULL,
                themes_json TEXT NOT NULL,
                effective_from TEXT,
                effective_to TEXT,
                status TEXT NOT NULL,
                canonical_url TEXT,
                FOREIGN KEY (parent_doc_id) REFERENCES legal_documents(doc_id)
                    ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_chunks_parent_doc
                ON legal_chunks(parent_doc_id);
            CREATE INDEX IF NOT EXISTS idx_chunks_article_number
                ON legal_chunks(article_number);
            CREATE INDEX IF NOT EXISTS idx_chunks_source_type
                ON legal_chunks(source_type);

            CREATE VIRTUAL TABLE IF NOT EXISTS legal_chunks_fts USING fts5(
                chunk_id UNINDEXED,
                citation_label,
                article_number,
                text,
                themes_text,
                tokenize='unicode61 remove_diacritics 2'
            );
            """
        )
        self._conn.commit()

    def upsert_document(self, document: LegalDocument) -> None:
        """Insere ou met a jour un document parent."""
        with self._conn:
            self._upsert_document_row(document)

    def upsert_chunk(self, chunk: LegalChunk) -> None:
        """Insere ou met a jour un chunk enfant et son index FTS5."""
        with self._conn:
            self._upsert_chunk_row(chunk)

    def upsert_batch(
        self,
        documents: Sequence[LegalDocument],
        chunks: Sequence[LegalChunk],
    ) -> None:
        """Insere ou met a jour un lot de documents et chunks en une transaction."""
        with self._conn:
            for doc in documents:
                self._upsert_document_row(doc)
            for chunk in chunks:
                self._upsert_chunk_row(chunk)

    def _upsert_document_row(self, document: LegalDocument) -> None:
        self._conn.execute(
            """
            INSERT INTO legal_documents (
                doc_id, source_type, source_name, code_id, title,
                breadcrumb_json, full_text, themes_json,
                effective_from, effective_to, canonical_url, ingested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_id) DO UPDATE SET
                source_type = excluded.source_type,
                source_name = excluded.source_name,
                code_id = excluded.code_id,
                title = excluded.title,
                breadcrumb_json = excluded.breadcrumb_json,
                full_text = excluded.full_text,
                themes_json = excluded.themes_json,
                effective_from = excluded.effective_from,
                effective_to = excluded.effective_to,
                canonical_url = excluded.canonical_url,
                ingested_at = excluded.ingested_at
            """,
            (
                document.doc_id,
                document.source_type.value,
                document.source_name,
                document.code_id,
                document.title,
                json.dumps(document.breadcrumb, ensure_ascii=False),
                document.full_text,
                json.dumps([t.value for t in document.themes]),
                document.effective_from.isoformat() if document.effective_from else None,
                document.effective_to.isoformat() if document.effective_to else None,
                document.canonical_url,
                document.ingested_at.isoformat(),
            ),
        )

    def _upsert_chunk_row(self, chunk: LegalChunk) -> None:
        self._conn.execute(
            """
            INSERT INTO legal_chunks (
                chunk_id, parent_doc_id, source_type, source_name, citation_label,
                article_number, text, cross_references_json, themes_json,
                effective_from, effective_to, status, canonical_url
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(chunk_id) DO UPDATE SET
                parent_doc_id = excluded.parent_doc_id,
                source_type = excluded.source_type,
                source_name = excluded.source_name,
                citation_label = excluded.citation_label,
                article_number = excluded.article_number,
                text = excluded.text,
                cross_references_json = excluded.cross_references_json,
                themes_json = excluded.themes_json,
                effective_from = excluded.effective_from,
                effective_to = excluded.effective_to,
                status = excluded.status,
                canonical_url = excluded.canonical_url
            """,
            (
                chunk.chunk_id,
                chunk.parent_doc_id,
                chunk.source_type.value,
                chunk.source_name,
                chunk.citation_label,
                chunk.article_number,
                chunk.text,
                json.dumps(chunk.cross_references, ensure_ascii=False),
                json.dumps([t.value for t in chunk.themes]),
                chunk.effective_from.isoformat() if chunk.effective_from else None,
                chunk.effective_to.isoformat() if chunk.effective_to else None,
                chunk.status,
                chunk.canonical_url,
            ),
        )
        self._conn.execute(
            "DELETE FROM legal_chunks_fts WHERE chunk_id = ?",
            (chunk.chunk_id,),
        )
        self._conn.execute(
            """
            INSERT INTO legal_chunks_fts (
                chunk_id, citation_label, article_number, text, themes_text
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                chunk.chunk_id,
                chunk.citation_label,
                chunk.article_number or "",
                chunk.text,
                " ".join(t.value for t in chunk.themes),
            ),
        )

    def get_document(self, doc_id: str) -> LegalDocument | None:
        """Retourne un document parent par identifiant."""
        row = self._conn.execute(
            "SELECT * FROM legal_documents WHERE doc_id = ?",
            (doc_id,),
        ).fetchone()
        return self._row_to_document(row) if row else None

    def get_chunk(self, chunk_id: str) -> LegalChunk | None:
        """Retourne un chunk enfant par identifiant."""
        row = self._conn.execute(
            "SELECT * FROM legal_chunks WHERE chunk_id = ?",
            (chunk_id,),
        ).fetchone()
        return self._row_to_chunk(row) if row else None

    def search(self, query: SearchQuery) -> list[SearchResult]:
        """Recherche plein texte BM25 avec filtres metier, date de vigueur et parent."""
        fts_expr = _build_fts_match_expression(query.query_text)
        if not fts_expr:
            return []

        sql_parts = [
            """
            SELECT c.*, (-bm25(legal_chunks_fts, 0.0, 4.0, 12.0, 1.0, 2.0)) AS rank_score
            FROM legal_chunks_fts
            JOIN legal_chunks AS c ON c.chunk_id = legal_chunks_fts.chunk_id
            WHERE legal_chunks_fts MATCH ?
            """
        ]
        params: list[object] = [fts_expr]

        if query.source_types:
            placeholders = ", ".join("?" for _ in query.source_types)
            sql_parts.append(f"AND c.source_type IN ({placeholders})")
            params.extend(st.value for st in query.source_types)

        if query.as_of_date is not None:
            iso_date = query.as_of_date.isoformat()
            sql_parts.append(
                "AND (c.effective_from IS NULL OR c.effective_from <= ?) "
                "AND (c.effective_to IS NULL OR c.effective_to >= ?)"
            )
            params.extend([iso_date, iso_date])

        sql_parts.append("ORDER BY rank_score DESC")
        # Sur-echantillonnage si filtrage par themes cote Python
        fetch_limit = query.limit * 5 if query.themes else query.limit
        sql_parts.append("LIMIT ?")
        params.append(fetch_limit)

        rows = self._conn.execute("\n".join(sql_parts), params).fetchall()

        requested_themes = set(query.themes)
        results: list[SearchResult] = []
        parent_cache: dict[str, LegalDocument | None] = {}

        for row in rows:
            chunk = self._row_to_chunk(row)
            if requested_themes and not requested_themes.intersection(chunk.themes):
                continue

            parent_doc: LegalDocument | None = None
            if query.include_parent_context:
                if chunk.parent_doc_id not in parent_cache:
                    parent_cache[chunk.parent_doc_id] = self.get_document(chunk.parent_doc_id)
                parent_doc = parent_cache[chunk.parent_doc_id]

            results.append(
                SearchResult(
                    chunk=chunk,
                    parent_doc=parent_doc,
                    score=float(row["rank_score"]),
                )
            )
            if len(results) >= query.limit:
                break

        return results

    def count_stats(self) -> dict[str, int]:
        """Retourne le nombre de documents parents et de chunks indexes."""
        doc_count = int(
            self._conn.execute("SELECT COUNT(*) FROM legal_documents").fetchone()[0]
        )
        chunk_count = int(
            self._conn.execute("SELECT COUNT(*) FROM legal_chunks").fetchone()[0]
        )
        return {"documents": doc_count, "chunks": chunk_count}

    @staticmethod
    def _row_to_document(row: sqlite3.Row) -> LegalDocument:
        return LegalDocument(
            doc_id=row["doc_id"],
            source_type=SourceType(row["source_type"]),
            source_name=row["source_name"],
            code_id=row["code_id"],
            title=row["title"],
            breadcrumb=json.loads(row["breadcrumb_json"]),
            full_text=row["full_text"],
            themes=[LegalTheme(t) for t in json.loads(row["themes_json"])],
            effective_from=(
                date.fromisoformat(row["effective_from"]) if row["effective_from"] else None
            ),
            effective_to=(
                date.fromisoformat(row["effective_to"]) if row["effective_to"] else None
            ),
            canonical_url=row["canonical_url"],
            ingested_at=datetime.fromisoformat(row["ingested_at"]),
        )

    @staticmethod
    def _row_to_chunk(row: sqlite3.Row) -> LegalChunk:
        return LegalChunk(
            chunk_id=row["chunk_id"],
            parent_doc_id=row["parent_doc_id"],
            source_type=SourceType(row["source_type"]),
            source_name=row["source_name"],
            citation_label=row["citation_label"],
            article_number=row["article_number"],
            text=row["text"],
            cross_references=json.loads(row["cross_references_json"]),
            themes=[LegalTheme(t) for t in json.loads(row["themes_json"])],
            effective_from=(
                date.fromisoformat(row["effective_from"]) if row["effective_from"] else None
            ),
            effective_to=(
                date.fromisoformat(row["effective_to"]) if row["effective_to"] else None
            ),
            status=row["status"],
            canonical_url=row["canonical_url"],
        )

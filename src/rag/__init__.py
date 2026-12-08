"""Socle lecture seule : Query Rewriting juridique, RAG Droit/Fiscalite et Base Open Data."""

from src.rag.legifrance import (
    IngestionReport,
    LegifranceClient,
    ingest_code_scope,
    parse_code_section_payload,
)
from src.rag.models import (
    BofipScopeEntry,
    CodeScopeEntry,
    CodeSectionTarget,
    CorpusScopeManifest,
    JurisprudenceScopeEntry,
    LegalChunk,
    LegalDocument,
    LegalTheme,
    SearchQuery,
    SearchResult,
    SourceType,
)
from src.rag.repository import LegalCorpusRepository, SQLiteLegalRepository
from src.rag.scope import DEFAULT_SCOPE_PATH, load_corpus_scope

__all__ = [
    "BofipScopeEntry",
    "CodeScopeEntry",
    "CodeSectionTarget",
    "CorpusScopeManifest",
    "DEFAULT_SCOPE_PATH",
    "IngestionReport",
    "JurisprudenceScopeEntry",
    "LegalChunk",
    "LegalCorpusRepository",
    "LegalDocument",
    "LegalTheme",
    "LegifranceClient",
    "SQLiteLegalRepository",
    "SearchQuery",
    "SearchResult",
    "SourceType",
    "ingest_code_scope",
    "load_corpus_scope",
    "parse_code_section_payload",
]

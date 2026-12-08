"""Socle lecture seule : Query Rewriting juridique, RAG Droit/Fiscalite et Base Open Data."""

from src.rag.bofip import (
    BofipClient,
    BofipIngestionReport,
    ingest_bofip_scope,
    parse_bofip_record,
)
from src.rag.evals import (
    DEFAULT_EVAL_BENCHMARK_PATH,
    EvalBenchmark,
    EvalCase,
    EvalCaseResult,
    EvalReport,
    load_eval_benchmark,
    run_retrieval_eval,
)
from src.rag.jurisprudence import (
    JurisprudenceIngestionReport,
    ingest_jurisprudence_scope,
    parse_juri_payload,
)
from src.rag.legifrance import (
    IngestionReport,
    LegifranceClient,
    ingest_code_scope,
    parse_code_section_payload,
    parse_single_article_payload,
)
from src.rag.models import (
    BofipScopeEntry,
    CodeArticleTarget,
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
    "BofipClient",
    "BofipIngestionReport",
    "BofipScopeEntry",
    "CodeArticleTarget",
    "CodeScopeEntry",
    "CodeSectionTarget",
    "CorpusScopeManifest",
    "DEFAULT_EVAL_BENCHMARK_PATH",
    "DEFAULT_SCOPE_PATH",
    "EvalBenchmark",
    "EvalCase",
    "EvalCaseResult",
    "EvalReport",
    "IngestionReport",
    "JurisprudenceIngestionReport",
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
    "ingest_bofip_scope",
    "ingest_code_scope",
    "ingest_jurisprudence_scope",
    "load_corpus_scope",
    "load_eval_benchmark",
    "parse_bofip_record",
    "parse_code_section_payload",
    "parse_juri_payload",
    "parse_single_article_payload",
    "run_retrieval_eval",
]

"""Evaluation deterministe de la qualite de rappel (Recall@K et MRR) du socle RAG."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from src.rag.models import LegalTheme, SearchQuery, SourceType
from src.rag.repository import LegalCorpusRepository

DEFAULT_EVAL_BENCHMARK_PATH = Path(__file__).resolve().parent / "eval_benchmark.yaml"


class EvalCase(BaseModel):
    """Question juridique ou fiscale de reference avec cibles normatives attendues."""

    case_id: str = Field(..., min_length=1)
    category: str = Field(..., min_length=1)
    query_text: str = Field(..., min_length=1)
    themes: list[LegalTheme] = Field(default_factory=list)
    source_types: list[SourceType] = Field(default_factory=list)
    as_of_date: date | None = None
    expected_any_citation: list[str] = Field(..., min_length=1)
    top_k: int = Field(default=3, ge=1, le=20)


class EvalBenchmark(BaseModel):
    """Jeu declaratif de tests de rappel pour le socle RAG Droit & Fiscalite."""

    version: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    cases: list[EvalCase] = Field(..., min_length=1)


class EvalCaseResult(BaseModel):
    """Resultat unitaire d'une question du benchmark."""

    case_id: str
    category: str
    passed: bool
    rank_found: int | None = None
    reciprocal_rank: float
    top_citations: list[str] = Field(default_factory=list)
    expected_any_citation: list[str] = Field(default_factory=list)


class EvalReport(BaseModel):
    """Synthese chiffree Recall@K et MRR d'une execution du benchmark RAG."""

    benchmark_version: str
    total_cases: int
    passed_cases: int
    recall_at_k: float
    mrr: float
    by_category: dict[str, float] = Field(default_factory=dict)
    failed_case_ids: list[str] = Field(default_factory=list)
    results: list[EvalCaseResult] = Field(default_factory=list)


def load_eval_benchmark(benchmark_path: Path | None = None) -> EvalBenchmark:
    """Charge et valide par Pydantic la batterie YAML de tests de rappel."""
    path = benchmark_path or DEFAULT_EVAL_BENCHMARK_PATH
    raw = path.read_text(encoding="utf-8")
    return EvalBenchmark.model_validate(yaml.safe_load(raw))


def _matches_expected(
    citation_label: str,
    article_number: str | None,
    expected_any: list[str],
) -> bool:
    haystack = f"{citation_label} {article_number or ''}".lower()
    return any(target.lower() in haystack for target in expected_any)


def run_retrieval_eval(
    repository: LegalCorpusRepository,
    benchmark: EvalBenchmark,
) -> EvalReport:
    """Execute chaque question du benchmark contre le repository et calcule Recall@K et MRR."""
    results: list[EvalCaseResult] = []
    category_totals: dict[str, int] = {}
    category_hits: dict[str, int] = {}

    for case in benchmark.cases:
        hits = repository.search(
            SearchQuery(
                query_text=case.query_text,
                themes=case.themes,
                source_types=case.source_types,
                as_of_date=case.as_of_date,
                include_parent_context=False,
                limit=case.top_k,
            )
        )
        top_citations = [h.chunk.citation_label for h in hits]
        rank_found: int | None = None
        for idx, hit in enumerate(hits, start=1):
            if _matches_expected(
                hit.chunk.citation_label,
                hit.chunk.article_number,
                case.expected_any_citation,
            ):
                rank_found = idx
                break

        passed = rank_found is not None
        rr = 1.0 / rank_found if rank_found is not None else 0.0
        results.append(
            EvalCaseResult(
                case_id=case.case_id,
                category=case.category,
                passed=passed,
                rank_found=rank_found,
                reciprocal_rank=rr,
                top_citations=top_citations,
                expected_any_citation=case.expected_any_citation,
            )
        )
        category_totals[case.category] = category_totals.get(case.category, 0) + 1
        if passed:
            category_hits[case.category] = category_hits.get(case.category, 0) + 1

    total = len(results)
    passed_count = sum(1 for r in results if r.passed)
    recall = passed_count / total if total else 0.0
    mrr = sum(r.reciprocal_rank for r in results) / total if total else 0.0
    by_category = {
        cat: round(category_hits.get(cat, 0) / count, 4)
        for cat, count in sorted(category_totals.items())
    }
    failed_ids = [r.case_id for r in results if not r.passed]

    return EvalReport(
        benchmark_version=benchmark.version,
        total_cases=total,
        passed_cases=passed_count,
        recall_at_k=round(recall, 4),
        mrr=round(mrr, 4),
        by_category=by_category,
        failed_case_ids=failed_ids,
        results=results,
    )

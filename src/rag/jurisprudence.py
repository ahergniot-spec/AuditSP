"""Ingestion de la jurisprudence structurante DSP (Conseil d'Etat via PISTE CETAT et CJUE)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, Field

from src.rag.legifrance import LegifranceClient, extract_cross_references, html_to_plain_text
from src.rag.models import (
    CorpusScopeManifest,
    JurisprudenceScopeEntry,
    LegalChunk,
    LegalDocument,
    SourceType,
)
from src.rag.repository import LegalCorpusRepository

_DEFAULT_CHUNK_MAX_CHARS = 1600


def _extract_sommaire_text(raw_sommaire: Any) -> str:
    """Extrait les resumés et abstrats du Recueil Lebon retournes par /consult/juri."""
    if not raw_sommaire:
        return ""
    if isinstance(raw_sommaire, str):
        return raw_sommaire.strip()
    if isinstance(raw_sommaire, list):
        parts: list[str] = []
        for item in raw_sommaire:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict):
                for key in ("resumePrincipal", "autreResume", "abstrats"):
                    val = item.get(key)
                    if isinstance(val, str) and val.strip():
                        parts.append(html_to_plain_text(val) if "<" in val else val.strip())
        return "\n".join(parts)
    return ""


def _group_paragraphs(text: str, max_chars: int = _DEFAULT_CHUNK_MAX_CHARS) -> list[str]:
    """Regroupe les considerants/paragraphes sans couper au milieu d'une phrase."""
    raw_paragraphs = [p.strip() for p in text.splitlines() if p.strip()]
    if not raw_paragraphs:
        return []

    blocks: list[str] = []
    current: list[str] = []
    current_len = 0

    for para in raw_paragraphs:
        addition = len(para) + (1 if current else 0)
        if current and current_len + addition > max_chars:
            blocks.append("\n".join(current))
            current = [para]
            current_len = len(para)
        else:
            current.append(para)
            current_len += addition

    if current:
        blocks.append("\n".join(current))
    return blocks


def parse_juri_payload(
    payload: dict[str, Any] | None,
    *,
    entry: JurisprudenceScopeEntry,
    cetat_id: str | None = None,
) -> tuple[list[LegalDocument], list[LegalChunk]]:
    """Construit le document parent (arret complet) et les chunks enfants (resume + considerants).

    Si `payload` est None (ex. arret CJUE hors fond CETAT), indexe neanmoins la fiche
    structuree issue du manifeste afin d'assurer la couverture complete du Bloc 5.
    """
    text_obj = payload.get("text") if isinstance(payload, dict) else None
    resolved_id = (
        str(text_obj.get("id"))
        if isinstance(text_obj, dict) and text_obj.get("id")
        else (cetat_id or entry.legifrance_id or f"JURI-{entry.case_number}")
    )

    sommaire_text = (
        _extract_sommaire_text(text_obj.get("sommaire"))
        if isinstance(text_obj, dict)
        else ""
    )
    body_text = ""
    if isinstance(text_obj, dict):
        raw_html = str(text_obj.get("texteHtml") or "")
        raw_plain = str(text_obj.get("texte") or "")
        body_text = html_to_plain_text(raw_html) if raw_html.strip() else raw_plain.strip()

    canonical_url = entry.canonical_url
    if not canonical_url and resolved_id.startswith("CETATEXT"):
        canonical_url = f"https://www.legifrance.gouv.fr/ceta/id/{resolved_id}/"

    citation_base = (
        f"{entry.case_name} ({entry.decision_date.isoformat()}, n° {entry.case_number})"
    )
    summary_parts = [f"Principe : {entry.principle_summary}"]
    if sommaire_text:
        summary_parts.append(f"Sommaire officiel :\n{sommaire_text}")
    summary_block = "\n\n".join(summary_parts)

    full_sections = [citation_base, summary_block]
    if body_text:
        full_sections.append(f"Texte de la decision :\n{body_text}")
    full_text = "\n\n".join(full_sections)

    doc = LegalDocument(
        doc_id=resolved_id,
        source_type=SourceType.JURISPRUDENCE,
        source_name=entry.court,
        code_id=entry.case_number,
        title=citation_base,
        breadcrumb=[entry.court, entry.case_name, f"n° {entry.case_number}"],
        full_text=full_text,
        themes=list(entry.themes),
        effective_from=entry.decision_date,
        effective_to=None,
        canonical_url=canonical_url,
    )

    chunks: list[LegalChunk] = [
        LegalChunk(
            chunk_id=f"{resolved_id}#resume",
            parent_doc_id=resolved_id,
            source_type=SourceType.JURISPRUDENCE,
            source_name=entry.court,
            citation_label=f"{citation_base} — Synthese",
            article_number=entry.case_number,
            text=summary_block,
            cross_references=extract_cross_references(summary_block),
            themes=list(entry.themes),
            effective_from=entry.decision_date,
            effective_to=None,
            status="VIGUEUR",
            canonical_url=canonical_url,
        )
    ]

    for idx, block in enumerate(_group_paragraphs(body_text), start=1):
        chunks.append(
            LegalChunk(
                chunk_id=f"{resolved_id}#part-{idx}",
                parent_doc_id=resolved_id,
                source_type=SourceType.JURISPRUDENCE,
                source_name=entry.court,
                citation_label=f"{citation_base} — Extrait {idx}",
                article_number=entry.case_number,
                text=block,
                cross_references=extract_cross_references(block),
                themes=list(entry.themes),
                effective_from=entry.decision_date,
                effective_to=None,
                status="VIGUEUR",
                canonical_url=canonical_url,
            )
        )

    return [doc], chunks


class JurisprudenceIngestionReport(BaseModel):
    """Compte-rendu chiffre de l'ingestion du Bloc 5 (Jurisprudence)."""

    cases_processed: list[str] = Field(default_factory=list)
    fetched_from_cetat: list[str] = Field(default_factory=list)
    fallback_summary_only: list[str] = Field(default_factory=list)
    documents_ingested: int = 0
    chunks_ingested: int = 0


def _is_french_admin_court(court: str) -> bool:
    lowered = court.lower()
    return "conseil" in lowered or "caa" in lowered or "cour administrative" in lowered


def ingest_jurisprudence_scope(
    client: LegifranceClient,
    repository: LegalCorpusRepository,
    scope: CorpusScopeManifest,
    *,
    case_numbers: Sequence[str] | None = None,
) -> JurisprudenceIngestionReport:
    """Ingere les grands arrets du manifeste (CETAT via PISTE + fiches CJUE)."""
    allowed = {num.upper() for num in case_numbers} if case_numbers else None
    report = JurisprudenceIngestionReport()

    for entry in scope.jurisprudence:
        if allowed is not None and entry.case_number.upper() not in allowed:
            continue

        payload: dict[str, Any] | None = None
        cetat_id = entry.legifrance_id

        if _is_french_admin_court(entry.court):
            if not cetat_id:
                cetat_id = client.search_cetat_by_case_number(entry.case_number)
            if cetat_id:
                payload = client.fetch_juri_by_id(cetat_id)
                report.fetched_from_cetat.append(entry.case_number)
            else:
                report.fallback_summary_only.append(entry.case_number)
        else:
            report.fallback_summary_only.append(entry.case_number)

        docs, chunks = parse_juri_payload(payload, entry=entry, cetat_id=cetat_id)
        repository.upsert_batch(docs, chunks)
        report.cases_processed.append(entry.case_number)
        report.documents_ingested += len(docs)
        report.chunks_ingested += len(chunks)

    return report

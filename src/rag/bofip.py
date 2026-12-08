"""Connecteur lecture seule vers l'API Open Data BOFiP (DGFiP) et parseur structurel.

Interroge le jeu de donnees officiel `bofip-vigueur` (data.economie.gouv.fr),
decoupe chaque fiche par grande division `<h1>` (document parent pour conserver
principe + exceptions) et par paragraphe numerote officiel `§` (chunk enfant),
puis indexe le tout dans le repository RAG.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser
from typing import Any

import httpx
from pydantic import BaseModel, Field

from src.rag.models import (
    BofipScopeEntry,
    CorpusScopeManifest,
    LegalChunk,
    LegalDocument,
    SourceType,
)
from src.rag.repository import LegalCorpusRepository

DEFAULT_BOFIP_API_URL = (
    "https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/bofip-vigueur/records"
)

_BOI_REF_RE = re.compile(r"\bBOI(?:-[A-Z0-9]+){2,}\b")
_CGI_REF_RE = re.compile(
    r"\barticles?\s+(\d+(?:\s+[A-Z])?(?:\s+(?:bis|ter|quater|quinquies|sexies|septies|octies))?)"
    r"\s+du\s+CGI\b",
    re.IGNORECASE,
)


@dataclass
class _ParsedParagraph:
    """Paragraphe officiel numerote (§) ou bloc introductif dans une division BOFiP."""

    number: str | None
    heading_path: list[str]
    lines: list[str] = field(default_factory=list)


@dataclass
class _ParsedDivision:
    """Grande division <h1> d'une fiche BOFiP (unite parente pour Parent-Child)."""

    index: int
    title: str
    paragraphs: list[_ParsedParagraph] = field(default_factory=list)


def _normalize_bofip_html(raw_html: str) -> str:
    """Corrige les guillemets doubles (`class=""...""`) presents dans l'export Open Data BOFiP."""
    if '""' not in raw_html:
        return raw_html
    return raw_html.replace('""', '"')


class _BofipStructureParser(HTMLParser):
    """Parse le HTML BOFiP en divisions <h1> et paragraphes numerotes officiels (§)."""

    def __init__(self, default_title: str) -> None:
        super().__init__()
        self._default_title = default_title
        self.divisions: list[_ParsedDivision] = []
        self._current_division: _ParsedDivision | None = None
        self._current_paragraph: _ParsedParagraph | None = None
        self._heading_stack: dict[int, str] = {}
        self._pending_headings: list[str] = []

        self._active_tag: str | None = None
        self._active_is_para_num: bool = False
        self._buffer: list[str] = []

    def _ensure_division(self, title: str | None = None) -> _ParsedDivision:
        if self._current_division is None:
            div = _ParsedDivision(
                index=len(self.divisions),
                title=title or self._default_title,
            )
            self.divisions.append(div)
            self._current_division = div
        return self._current_division

    def _current_heading_path(self) -> list[str]:
        return [self._heading_stack[lvl] for lvl in sorted(self._heading_stack)]

    def _ensure_paragraph(self, number: str | None = None) -> _ParsedParagraph:
        div = self._ensure_division()
        if self._current_paragraph is None or number is not None:
            para = _ParsedParagraph(
                number=number,
                heading_path=self._current_heading_path(),
                lines=list(self._pending_headings),
            )
            self._pending_headings.clear()
            div.paragraphs.append(para)
            self._current_paragraph = para
        elif self._pending_headings:
            self._current_paragraph.lines.extend(self._pending_headings)
            self._pending_headings.clear()
        return self._current_paragraph

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        css_class = (attr_map.get("class") or "").lower()

        if tag in {"h1", "h2", "h3", "h4"}:
            self._active_tag = tag
            self._active_is_para_num = False
            self._buffer = []
        elif tag in {"p", "li", "tr"}:
            self._active_tag = tag
            self._active_is_para_num = "numero-de-paragraphe" in css_class
            self._buffer = []
        elif tag == "br" and self._active_tag is not None:
            self._buffer.append(" ")

    def handle_data(self, data: str) -> None:
        if self._active_tag is not None:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != self._active_tag:
            return

        text = " ".join("".join(self._buffer).split())
        self._active_tag = None
        is_para_num = self._active_is_para_num
        self._active_is_para_num = False
        self._buffer = []

        if not text:
            return

        if tag in {"h1", "h2", "h3", "h4"}:
            level = int(tag[1])
            self._heading_stack = {k: v for k, v in self._heading_stack.items() if k < level}
            self._heading_stack[level] = text
            if level == 1:
                self._current_division = _ParsedDivision(
                    index=len(self.divisions),
                    title=text,
                )
                self.divisions.append(self._current_division)
                self._current_paragraph = None
                self._pending_headings.clear()
            else:
                self._pending_headings.append(text)
            return

        if is_para_num and text.isdigit():
            self._ensure_paragraph(number=text)
            return

        para = self._ensure_paragraph()
        para.lines.append(text)


def extract_bofip_cross_references(text: str, own_bofip_id: str) -> list[str]:
    """Extrait les renvois vers d'autres fiches BOFiP et articles du CGI."""
    refs: list[str] = []
    seen: set[str] = {own_bofip_id.upper()}

    for match in _BOI_REF_RE.finditer(text):
        ref = match.group(0)
        key = ref.upper()
        if key not in seen:
            seen.add(key)
            refs.append(ref)

    for match in _CGI_REF_RE.finditer(text):
        article = " ".join(match.group(1).split())
        ref = f"Art. {article} CGI"
        key = ref.upper()
        if key not in seen:
            seen.add(key)
            refs.append(ref)

    return refs


def _parse_iso_date(raw_date: str | None) -> date | None:
    if not raw_date:
        return None
    try:
        return date.fromisoformat(raw_date[:10])
    except ValueError:
        return None


def parse_bofip_record(
    record: dict[str, Any],
    *,
    entry: BofipScopeEntry,
) -> tuple[list[LegalDocument], list[LegalChunk]]:
    """Convertit un enregistrement Open Data BOFiP en documents parents et chunks §."""
    bofip_id = str(record.get("identifiant_juridique") or entry.bofip_id).strip()
    title = str(record.get("titre") or entry.title).strip()
    effective_from = _parse_iso_date(record.get("debut_de_validite"))
    canonical_url = record.get("permalien")
    raw_html = str(record.get("contenu_html") or "")
    plain_fallback = str(record.get("contenu") or "").strip()

    base_breadcrumb = [part.strip() for part in title.split(" - ") if part.strip()]

    documents: list[LegalDocument] = []
    chunks: list[LegalChunk] = []

    if raw_html.strip():
        parser = _BofipStructureParser(default_title=title)
        parser.feed(_normalize_bofip_html(raw_html))
        parser.close()

        for div in parser.divisions:
            valid_paragraphs = [p for p in div.paragraphs if p.lines]
            if not valid_paragraphs:
                continue

            doc_id = f"{bofip_id}#div-{div.index}"
            div_blocks: list[str] = []
            div_breadcrumb = (
                [*base_breadcrumb, div.title]
                if div.title != title
                else base_breadcrumb
            )

            for p_idx, para in enumerate(valid_paragraphs):
                body = "\n".join(para.lines).strip()
                if not body:
                    continue

                if para.number is not None:
                    chunk_id = f"{bofip_id}#p-{para.number}"
                    citation_label = f"{bofip_id} § {para.number}"
                    header_prefix = f"§ {para.number}"
                else:
                    chunk_id = f"{bofip_id}#div-{div.index}-intro-{p_idx}"
                    citation_label = f"{bofip_id} ({div.title})"
                    header_prefix = div.title

                # Eviter les collisions d'ID si un numero de paragraphe apparait deux fois
                if any(c.chunk_id == chunk_id for c in chunks):
                    chunk_id = f"{chunk_id}-{div.index}-{p_idx}"

                chunks.append(
                    LegalChunk(
                        chunk_id=chunk_id,
                        parent_doc_id=doc_id,
                        source_type=SourceType.BOFIP,
                        source_name="BOFiP",
                        citation_label=citation_label,
                        article_number=bofip_id,
                        text=body,
                        cross_references=extract_bofip_cross_references(body, bofip_id),
                        themes=list(entry.themes),
                        effective_from=effective_from,
                        effective_to=None,
                        status="VIGUEUR",
                        canonical_url=canonical_url,
                    )
                )
                div_blocks.append(f"{header_prefix}\n{body}")

            if div_blocks:
                documents.append(
                    LegalDocument(
                        doc_id=doc_id,
                        source_type=SourceType.BOFIP,
                        source_name="BOFiP",
                        code_id=bofip_id,
                        title=f"{bofip_id} - {div.title}",
                        breadcrumb=div_breadcrumb,
                        full_text="\n\n".join(div_blocks),
                        themes=list(entry.themes),
                        effective_from=effective_from,
                        effective_to=None,
                        canonical_url=canonical_url,
                    )
                )

    if not documents and plain_fallback:
        doc_id = f"{bofip_id}#full"
        documents.append(
            LegalDocument(
                doc_id=doc_id,
                source_type=SourceType.BOFIP,
                source_name="BOFiP",
                code_id=bofip_id,
                title=title,
                breadcrumb=base_breadcrumb,
                full_text=plain_fallback,
                themes=list(entry.themes),
                effective_from=effective_from,
                effective_to=None,
                canonical_url=canonical_url,
            )
        )
        chunks.append(
            LegalChunk(
                chunk_id=f"{bofip_id}#p-0",
                parent_doc_id=doc_id,
                source_type=SourceType.BOFIP,
                source_name="BOFiP",
                citation_label=bofip_id,
                article_number=bofip_id,
                text=plain_fallback,
                cross_references=extract_bofip_cross_references(plain_fallback, bofip_id),
                themes=list(entry.themes),
                effective_from=effective_from,
                effective_to=None,
                status="VIGUEUR",
                canonical_url=canonical_url,
            )
        )

    return documents, chunks


class BofipClient:
    """Client HTTP lecture seule pour l'API Open Data BOFiP (DGFiP)."""

    def __init__(
        self,
        *,
        api_url: str = DEFAULT_BOFIP_API_URL,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self._api_url = api_url
        self._owns_client = http_client is None
        self._http = http_client or httpx.Client(timeout=timeout_seconds)

    def close(self) -> None:
        """Ferme le client HTTP si cree par cette instance."""
        if self._owns_client:
            self._http.close()

    def __enter__(self) -> BofipClient:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def fetch_document(self, bofip_id: str) -> dict[str, Any] | None:
        """Recupere la version en vigueur d'une fiche BOFiP par son identifiant juridique."""
        response = self._http.get(
            self._api_url,
            params={
                "where": f'identifiant_juridique="{bofip_id}"',
                "limit": 1,
            },
        )
        response.raise_for_status()
        payload = response.json()
        results = payload.get("results") or []
        if not results:
            return None
        record = results[0]
        return record if isinstance(record, dict) else None


class BofipIngestionReport(BaseModel):
    """Compte-rendu chiffre d'une ingestion BOFiP dans le socle RAG."""

    bofip_processed: list[str] = Field(default_factory=list)
    missing_ids: list[str] = Field(default_factory=list)
    documents_ingested: int = 0
    chunks_ingested: int = 0


def ingest_bofip_scope(
    client: BofipClient,
    repository: LegalCorpusRepository,
    scope: CorpusScopeManifest,
    *,
    bofip_ids: Sequence[str] | None = None,
) -> BofipIngestionReport:
    """Ingere les fiches BOFiP declarees dans le manifeste vers le repository."""
    allowed_ids = {bid.upper() for bid in bofip_ids} if bofip_ids else None
    report = BofipIngestionReport()

    for entry in scope.bofip:
        if allowed_ids is not None and entry.bofip_id.upper() not in allowed_ids:
            continue

        record = client.fetch_document(entry.bofip_id)
        if record is None:
            report.missing_ids.append(entry.bofip_id)
            continue

        docs, chunks = parse_bofip_record(record, entry=entry)
        repository.upsert_batch(docs, chunks)
        report.bofip_processed.append(entry.bofip_id)
        report.documents_ingested += len(docs)
        report.chunks_ingested += len(chunks)

    return report

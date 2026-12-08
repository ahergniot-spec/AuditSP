"""Verificateur deterministe anti-hallucination des citations et renvois internes.

Verifie mot pour mot chaque citation proposee par un LLM contre le texte extrait
du PDF source, confirme le numero de page exact et controle l'existence des cibles
de renvois internes (articles, annexes, chapitres). Toute citation non confirmee
est bloquee avant export.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from enum import StrEnum

from pydantic import BaseModel, Field, model_validator

_WHITESPACE_RE = re.compile(r"\s+")
_INTERNAL_REF_RE = re.compile(
    r"\b(?P<kind>article|art\.?|annexe|chapitre)\s+"
    r"(?P<ref>(?:\d+(?:\.\d+)*|[IVXLCDM]+))\b",
    re.IGNORECASE,
)


class SourcePage(BaseModel):
    """Texte extrait d'une page numerotee d'un PDF source."""

    page_number: int = Field(..., ge=1)
    text: str


class SourceDocument(BaseModel):
    """Document PDF parse conserve avec sa pagination exacte."""

    document_id: str = Field(..., min_length=1)
    filename: str = Field(..., min_length=1)
    pages: list[SourcePage] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _validate_unique_pages(self) -> SourceDocument:
        page_nums = [p.page_number for p in self.pages]
        if len(page_nums) != len(set(page_nums)):
            raise ValueError("Les numeros de pages doivent etre uniques dans un SourceDocument.")
        return self

    def get_page(self, page_number: int) -> SourcePage | None:
        """Retourne la page demandee ou None si absente."""
        for page in self.pages:
            if page.page_number == page_number:
                return page
        return None


class CitationStatus(StrEnum):
    """Statut deterministe d'une citation proposee avant export."""

    VERIFIED = "verified"
    WRONG_PAGE = "wrong_page"
    NOT_FOUND = "not_found"
    DOCUMENT_NOT_FOUND = "document_not_found"


class ProposedCitation(BaseModel):
    """Citation proposee par l'agent IA devant etre validee mot pour mot."""

    citation_id: str = Field(..., min_length=1)
    document_id: str = Field(..., min_length=1)
    claimed_page: int = Field(..., ge=1)
    quoted_text: str = Field(..., min_length=1)
    allow_whitespace_normalization: bool = True


class CitationVerificationResult(BaseModel):
    """Resultat deterministe de controle d'une citation."""

    citation_id: str
    document_id: str
    claimed_page: int
    status: CitationStatus
    is_allowed_for_export: bool
    actual_pages: list[int] = Field(default_factory=list)
    char_offset: int | None = None
    reason: str


class CitationExportGateReport(BaseModel):
    """Bilan global de blocage anti-hallucination avant export des livrables."""

    total_citations: int
    verified_count: int
    blocked_count: int
    export_approved: bool
    verified_results: list[CitationVerificationResult] = Field(default_factory=list)
    blocked_results: list[CitationVerificationResult] = Field(default_factory=list)


class InternalReferenceKind(StrEnum):
    """Type de cible d'un renvoi interne dans une convention de DSP."""

    ARTICLE = "article"
    ANNEXE = "annexe"
    CHAPITRE = "chapitre"


class ProposedInternalReference(BaseModel):
    """Renvoi interne a verifier (ex. 'Article 18.2' ou 'Annexe 4')."""

    kind: InternalReferenceKind
    identifier: str = Field(..., min_length=1)
    source_page: int | None = Field(default=None, ge=1)


class InternalReferenceResult(BaseModel):
    """Resultat de validation d'un renvoi interne contre le document source."""

    kind: InternalReferenceKind
    identifier: str
    is_valid: bool
    target_pages: list[int] = Field(default_factory=list)
    reason: str


def _normalize_for_exact_match(text: str) -> str:
    """Normalise uniquement les espaces/retours PDF et apostrophes typographiques.

    Ne fait JAMAIS de correspondance approximative (fuzzy) : chaque mot et
    chaque ponctuation restent verifies a l'identique.
    """
    unified = (
        text.replace("\u00a0", " ")
        .replace("\u202f", " ")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
    )
    return _WHITESPACE_RE.sub(" ", unified).strip()


def _find_exact_offset(
    haystack: str,
    needle: str,
    *,
    normalize_whitespace: bool,
) -> int | None:
    if normalize_whitespace:
        norm_haystack = _normalize_for_exact_match(haystack)
        norm_needle = _normalize_for_exact_match(needle)
        if not norm_needle:
            return None
        pos = norm_haystack.find(norm_needle)
        return pos if pos >= 0 else None

    pos = haystack.find(needle)
    return pos if pos >= 0 else None


def verify_citation(
    citation: ProposedCitation,
    documents_by_id: dict[str, SourceDocument],
) -> CitationVerificationResult:
    """Verifie mot pour mot une citation et son numero de page exact."""
    doc = documents_by_id.get(citation.document_id)
    if doc is None:
        return CitationVerificationResult(
            citation_id=citation.citation_id,
            document_id=citation.document_id,
            claimed_page=citation.claimed_page,
            status=CitationStatus.DOCUMENT_NOT_FOUND,
            is_allowed_for_export=False,
            reason=f"Piece source introuvable : '{citation.document_id}'.",
        )

    claimed_page_obj = doc.get_page(citation.claimed_page)
    if claimed_page_obj is not None:
        offset = _find_exact_offset(
            claimed_page_obj.text,
            citation.quoted_text,
            normalize_whitespace=citation.allow_whitespace_normalization,
        )
        if offset is not None:
            return CitationVerificationResult(
                citation_id=citation.citation_id,
                document_id=citation.document_id,
                claimed_page=citation.claimed_page,
                status=CitationStatus.VERIFIED,
                is_allowed_for_export=True,
                actual_pages=[citation.claimed_page],
                char_offset=offset,
                reason=f"Citation confirmee mot pour mot a la page {citation.claimed_page}.",
            )

    # Chercher si la citation exacte existe ailleurs dans le document (erreur de page)
    matching_pages: list[int] = []
    for page in doc.pages:
        if page.page_number == citation.claimed_page:
            continue
        if (
            _find_exact_offset(
                page.text,
                citation.quoted_text,
                normalize_whitespace=citation.allow_whitespace_normalization,
            )
            is not None
        ):
            matching_pages.append(page.page_number)

    if matching_pages:
        pages_str = ", ".join(str(p) for p in sorted(matching_pages))
        return CitationVerificationResult(
            citation_id=citation.citation_id,
            document_id=citation.document_id,
            claimed_page=citation.claimed_page,
            status=CitationStatus.WRONG_PAGE,
            is_allowed_for_export=False,
            actual_pages=sorted(matching_pages),
            reason=(
                f"Citation absente de la page annoncee ({citation.claimed_page}), "
                f"mais trouvee mot pour mot page(s) {pages_str} : bloquee avant correction."
            ),
        )

    return CitationVerificationResult(
        citation_id=citation.citation_id,
        document_id=citation.document_id,
        claimed_page=citation.claimed_page,
        status=CitationStatus.NOT_FOUND,
        is_allowed_for_export=False,
        reason=(
            "Citation introuvable mot pour mot dans la piece source "
            "(risque de paraphrase ou d'hallucination) : rejetee avant export."
        ),
    )


def verify_citations_for_export(
    citations: Sequence[ProposedCitation],
    documents: Sequence[SourceDocument],
) -> CitationExportGateReport:
    """Controle un lot complet de citations et bloque l'export si au moins une echoue."""
    docs_by_id = {doc.document_id: doc for doc in documents}
    verified: list[CitationVerificationResult] = []
    blocked: list[CitationVerificationResult] = []

    for citation in citations:
        result = verify_citation(citation, docs_by_id)
        if result.is_allowed_for_export:
            verified.append(result)
        else:
            blocked.append(result)

    return CitationExportGateReport(
        total_citations=len(citations),
        verified_count=len(verified),
        blocked_count=len(blocked),
        export_approved=len(blocked) == 0,
        verified_results=verified,
        blocked_results=blocked,
    )


def extract_internal_references(
    text: str,
    *,
    source_page: int | None = None,
) -> list[ProposedInternalReference]:
    """Extrait les renvois internes (Article X, Annexe Y, Chapitre Z) d'un texte contractuel."""
    found: list[ProposedInternalReference] = []
    seen: set[tuple[InternalReferenceKind, str]] = set()

    for match in _INTERNAL_REF_RE.finditer(text):
        raw_kind = match.group("kind").lower().rstrip(".")
        if raw_kind in {"article", "art"}:
            kind = InternalReferenceKind.ARTICLE
        elif raw_kind == "annexe":
            kind = InternalReferenceKind.ANNEXE
        else:
            kind = InternalReferenceKind.CHAPITRE

        identifier = match.group("ref").upper()
        key = (kind, identifier)
        if key not in seen:
            seen.add(key)
            found.append(
                ProposedInternalReference(
                    kind=kind,
                    identifier=identifier,
                    source_page=source_page,
                )
            )
    return found


def _build_heading_pattern(ref: ProposedInternalReference) -> re.Pattern[str]:
    """Construit une regex detectant l'intitule reel de la cible en debut de ligne."""
    escaped_id = re.escape(ref.identifier)
    if ref.kind == InternalReferenceKind.ARTICLE:
        prefix = r"(?:article|art\.?)"
    elif ref.kind == InternalReferenceKind.ANNEXE:
        prefix = r"annexe"
    else:
        prefix = r"chapitre"
    # L'intitule cible apparait en debut de ligne (evite de confondre un renvoi avec sa cible)
    return re.compile(
        rf"^\s*{prefix}\s+{escaped_id}(?:\s*[:\-–—.\s]|\s*$)",
        re.IGNORECASE | re.MULTILINE,
    )


def verify_internal_reference(
    reference: ProposedInternalReference,
    document: SourceDocument,
) -> InternalReferenceResult:
    """Verifie qu'un renvoi interne pointe vers un titre/article/annexe reellement present."""
    pattern = _build_heading_pattern(reference)
    target_pages = [
        page.page_number
        for page in document.pages
        if pattern.search(page.text) is not None
    ]
    if target_pages:
        pages_str = ", ".join(str(p) for p in sorted(target_pages))
        return InternalReferenceResult(
            kind=reference.kind,
            identifier=reference.identifier,
            is_valid=True,
            target_pages=sorted(target_pages),
            reason=(
                f"Cible '{reference.kind.value.capitalize()} {reference.identifier}' "
                f"confirmee page(s) {pages_str}."
            ),
        )
    return InternalReferenceResult(
        kind=reference.kind,
        identifier=reference.identifier,
        is_valid=False,
        target_pages=[],
        reason=(
            f"Renvoi interne casse : cible '{reference.kind.value.capitalize()} "
            f"{reference.identifier}' introuvable dans '{document.filename}'."
        ),
    )


def verify_internal_references(
    references: Sequence[ProposedInternalReference],
    document: SourceDocument,
) -> list[InternalReferenceResult]:
    """Valide une liste de renvois internes contre un document source."""
    return [verify_internal_reference(ref, document) for ref in references]

"""Schemas Pydantic du socle RAG Droit & Fiscalite (AuditSP)."""

from datetime import UTC, date, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class SourceType(StrEnum):
    """Type de source primaire officielle stockee dans le socle RAG."""

    CODE = "code"
    BOFIP = "bofip"
    JURISPRUDENCE = "jurisprudence"


class LegalTheme(StrEnum):
    """Themes metier DSP utilises pour taguer et filtrer le corpus."""

    CONCESSION_DEFINITION = "concession_definition"
    PASSATION = "passation"
    DUREE = "duree"
    BIENS = "biens"
    EQUILIBRE_FINANCIER = "equilibre_financier"
    SUBVENTION = "subvention"
    TVA = "tva"
    AMORTISSEMENT_PROVISION = "amortissement_provision"
    FISCALITE_LOCALE = "fiscalite_locale"
    RAD_CAR = "rad_car"
    AVENANT = "avenant"
    RESILIATION = "resiliation"
    IMPREVISION = "imprevision"
    PERSONNEL_L1224_1 = "personnel_l1224_1"
    DOMAINE_PUBLIC = "domaine_public"
    FCTVA = "fctva"


class LegalDocument(BaseModel):
    """Unite parente complete (section de code, sous-section BOFiP ou arret).

    Stockee pour le Parent-Child Retrieval afin que l'IA recoive toujours
    le principe juridique ET ses exceptions dans un meme contexte.
    """

    doc_id: str = Field(..., min_length=1)
    source_type: SourceType
    source_name: str = Field(..., min_length=1)
    code_id: str | None = None
    title: str = Field(..., min_length=1)
    breadcrumb: list[str] = Field(default_factory=list)
    full_text: str = Field(..., min_length=1)
    themes: list[LegalTheme] = Field(default_factory=list)
    effective_from: date | None = None
    effective_to: date | None = None
    canonical_url: str | None = None
    ingested_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class LegalChunk(BaseModel):
    """Unite enfant indexee (article de code, paragraphe BOFiP ou considerant)."""

    chunk_id: str = Field(..., min_length=1)
    parent_doc_id: str = Field(..., min_length=1)
    source_type: SourceType
    source_name: str = Field(..., min_length=1)
    citation_label: str = Field(..., min_length=1)
    article_number: str | None = None
    text: str = Field(..., min_length=1)
    cross_references: list[str] = Field(default_factory=list)
    themes: list[LegalTheme] = Field(default_factory=list)
    effective_from: date | None = None
    effective_to: date | None = None
    status: str = "VIGUEUR"
    canonical_url: str | None = None


class SearchQuery(BaseModel):
    """Requete juridique structuree (apres Query Rewriting, jamais de clause brute)."""

    query_text: str = Field(..., min_length=1)
    themes: list[LegalTheme] = Field(default_factory=list)
    source_types: list[SourceType] = Field(default_factory=list)
    as_of_date: date | None = None
    include_parent_context: bool = True
    limit: int = Field(default=5, ge=1, le=50)


class SearchResult(BaseModel):
    """Resultat d'une recherche dans le socle RAG avec contexte parent optionnel."""

    chunk: LegalChunk
    parent_doc: LegalDocument | None = None
    score: float


class CodeSectionTarget(BaseModel):
    """Section ciblee d'un code Legifrance a ingerer."""

    section_cid: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    themes: list[LegalTheme] = Field(default_factory=list)


class CodeArticleTarget(BaseModel):
    """Article unitaire cible d'un code Legifrance (ex. CGI sans ingerer tout le code)."""

    article_id: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    themes: list[LegalTheme] = Field(default_factory=list)


class CodeScopeEntry(BaseModel):
    """Declaration d'un code officiel dans le manifeste du perimetre V1."""

    code_key: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    legifrance_text_id: str = Field(..., min_length=1)
    sections: list[CodeSectionTarget] = Field(default_factory=list)
    articles: list[CodeArticleTarget] = Field(default_factory=list)
    article_numbers: list[str] = Field(default_factory=list)
    default_themes: list[LegalTheme] = Field(default_factory=list)


class BofipScopeEntry(BaseModel):
    """Declaration d'une serie ou fiche BOFiP dans le manifeste V1."""

    bofip_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    themes: list[LegalTheme] = Field(default_factory=list)
    notes: str | None = None


class JurisprudenceScopeEntry(BaseModel):
    """Declaration d'un grand arret structurant dans le manifeste V1."""

    case_name: str = Field(..., min_length=1)
    court: str = Field(..., min_length=1)
    decision_date: date
    case_number: str = Field(..., min_length=1)
    legifrance_id: str | None = None
    canonical_url: str | None = None
    themes: list[LegalTheme] = Field(default_factory=list)
    principle_summary: str = Field(..., min_length=1)


class CorpusScopeManifest(BaseModel):
    """Manifeste declaratif et versionne du perimetre RAG Droit & Fiscalite."""

    version: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    codes: list[CodeScopeEntry] = Field(default_factory=list)
    bofip: list[BofipScopeEntry] = Field(default_factory=list)
    jurisprudence: list[JurisprudenceScopeEntry] = Field(default_factory=list)

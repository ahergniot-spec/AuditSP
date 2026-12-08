"""Tests exhaustifs du verificateur anti-hallucination des citations et renvois internes."""

import pytest
from pydantic import ValidationError

from src.deterministic.citations import (
    CitationStatus,
    InternalReferenceKind,
    ProposedCitation,
    ProposedInternalReference,
    SourceDocument,
    SourcePage,
    extract_internal_references,
    verify_citation,
    verify_citations_for_export,
    verify_internal_reference,
    verify_internal_references,
)


def _sample_convention() -> SourceDocument:
    return SourceDocument(
        document_id="DOC-CONV-DSP",
        filename="convention_dsp_eau_synthetique.pdf",
        pages=[
            SourcePage(
                page_number=1,
                text=(
                    "CONVENTION DE DELEGATION DE SERVICE PUBLIC\n"
                    "Chapitre I : Objet et duree\n"
                    "Article 1 : Objet de la concession\n"
                    "La Collectivite confie au Delegataire l\u2019exploitation du service."
                ),
            ),
            SourcePage(
                page_number=12,
                text=(
                    "Article 18 : Biens de retour\n"
                    "Article 18.2 : Remise gratuite en fin de contrat\n"
                    "Les biens necessaires au fonctionnement\n"
                    "du service public reviennent gratuitement\u00a0a la Collectivite "
                    "(voir Annexe 4 et article 18.2)."
                ),
            ),
            SourcePage(
                page_number=45,
                text=(
                    "Annexe 4 : Inventaire des biens de retour et de reprise\n"
                    "Tableau recapitulatif des ouvrages concédés."
                ),
            ),
        ],
    )


def test_verify_citation_exact_match_with_pdf_whitespace_and_apostrophe() -> None:
    """Confirme mot pour mot une citation malgre les sauts de ligne et espaces insecables PDF."""
    doc = _sample_convention()
    citation = ProposedCitation(
        citation_id="CIT-01",
        document_id="DOC-CONV-DSP",
        claimed_page=12,
        quoted_text=(
            "Les biens necessaires au fonctionnement du service public "
            "reviennent gratuitement a la Collectivite"
        ),
    )
    res = verify_citation(citation, {doc.document_id: doc})
    assert res.status == CitationStatus.VERIFIED
    assert res.is_allowed_for_export is True
    assert res.actual_pages == [12]
    assert res.char_offset is not None


def test_verify_citation_strict_mode_rejects_whitespace_difference() -> None:
    """En mode strict (sans normalisation d'espaces), un saut de ligne manquant est rejete."""
    doc = _sample_convention()
    citation = ProposedCitation(
        citation_id="CIT-STRICT",
        document_id="DOC-CONV-DSP",
        claimed_page=12,
        quoted_text="Les biens necessaires au fonctionnement du service public",
        allow_whitespace_normalization=False,
    )
    res = verify_citation(citation, {doc.document_id: doc})
    assert res.status == CitationStatus.NOT_FOUND
    assert res.is_allowed_for_export is False


def test_verify_citation_detects_wrong_page_and_blocks_export() -> None:
    """Une citation exacte mais attribuee a la mauvaise page est bloquee avec la vraie page."""
    doc = _sample_convention()
    citation = ProposedCitation(
        citation_id="CIT-WRONG-PAGE",
        document_id="DOC-CONV-DSP",
        claimed_page=1,
        quoted_text="reviennent gratuitement a la Collectivite",
    )
    res = verify_citation(citation, {doc.document_id: doc})
    assert res.status == CitationStatus.WRONG_PAGE
    assert res.is_allowed_for_export is False
    assert res.actual_pages == [12]


def test_verify_citation_rejects_paraphrase_or_hallucination() -> None:
    """Une paraphrase LLM (un mot change) doit etre rejetee sans tolerance fuzzy."""
    doc = _sample_convention()
    citation = ProposedCitation(
        citation_id="CIT-HALLU",
        document_id="DOC-CONV-DSP",
        claimed_page=12,
        # 'gratuitement' remplace par 'sans frais' -> doit echouer
        quoted_text=(
            "Les biens necessaires au fonctionnement du service public "
            "reviennent sans frais a la Collectivite"
        ),
    )
    res = verify_citation(citation, {doc.document_id: doc})
    assert res.status == CitationStatus.NOT_FOUND
    assert res.is_allowed_for_export is False
    assert res.actual_pages == []


def test_verify_citation_handles_missing_document() -> None:
    """Une reference vers une piece inexistante est bloquee proprement."""
    doc = _sample_convention()
    citation = ProposedCitation(
        citation_id="CIT-NODOC",
        document_id="DOC-INCONNU",
        claimed_page=1,
        quoted_text="Objet de la concession",
    )
    res = verify_citation(citation, {doc.document_id: doc})
    assert res.status == CitationStatus.DOCUMENT_NOT_FOUND
    assert res.is_allowed_for_export is False


def test_export_gate_is_fail_closed() -> None:
    """Le portail d'export bloque tout le lot des qu'une seule citation echoue."""
    doc = _sample_convention()
    good = ProposedCitation(
        citation_id="CIT-OK",
        document_id="DOC-CONV-DSP",
        claimed_page=1,
        quoted_text="La Collectivite confie au Delegataire l'exploitation du service.",
    )
    bad = ProposedCitation(
        citation_id="CIT-KO",
        document_id="DOC-CONV-DSP",
        claimed_page=45,
        quoted_text="Clause inventee par le LLM",
    )

    gate_ok = verify_citations_for_export([good], [doc])
    assert gate_ok.export_approved is True
    assert gate_ok.verified_count == 1
    assert gate_ok.blocked_count == 0

    gate_blocked = verify_citations_for_export([good, bad], [doc])
    assert gate_blocked.export_approved is False
    assert gate_blocked.verified_count == 1
    assert gate_blocked.blocked_count == 1
    assert gate_blocked.blocked_results[0].citation_id == "CIT-KO"


def test_extract_and_verify_internal_references_valid_and_broken() -> None:
    """Detecte a la fois les renvois internes valides (Article 18.2, Annexe 4) et casses."""
    doc = _sample_convention()
    clause = (
        "Conformement a l'article 18.2, au Chapitre I, a l'Annexe 4 et a l'Annexe 9, "
        "le delegataire transmet l'inventaire."
    )
    refs = extract_internal_references(clause, source_page=12)
    results = verify_internal_references(refs, doc)
    by_key = {(r.kind, r.identifier): r for r in results}

    assert by_key[(InternalReferenceKind.ARTICLE, "18.2")].is_valid is True
    assert by_key[(InternalReferenceKind.ARTICLE, "18.2")].target_pages == [12]
    assert by_key[(InternalReferenceKind.CHAPITRE, "I")].is_valid is True
    assert by_key[(InternalReferenceKind.CHAPITRE, "I")].target_pages == [1]
    assert by_key[(InternalReferenceKind.ANNEXE, "4")].is_valid is True
    assert by_key[(InternalReferenceKind.ANNEXE, "4")].target_pages == [45]
    # Renvoi casse : Annexe 9 n'existe pas dans la convention
    assert by_key[(InternalReferenceKind.ANNEXE, "9")].is_valid is False
    assert by_key[(InternalReferenceKind.ANNEXE, "9")].target_pages == []


def test_internal_reference_does_not_self_match_inline_mention() -> None:
    """Une mention en milieu de phrase ('voir Annexe 7') ne valide pas l'existence de l'Annexe 7."""
    doc = SourceDocument(
        document_id="DOC-INLINE",
        filename="conv.pdf",
        pages=[
            SourcePage(
                page_number=3,
                text=(
                    "Article 5 : Tarifs\n"
                    "Les tarifs sont detailles en Annexe 7 du present contrat."
                ),
            )
        ],
    )
    res = verify_internal_reference(
        ProposedInternalReference(kind=InternalReferenceKind.ANNEXE, identifier="7"),
        doc,
    )
    assert res.is_valid is False


def test_source_document_rejects_duplicate_page_numbers() -> None:
    """Un SourceDocument ne peut pas contenir deux pages portant le meme numero."""
    with pytest.raises(ValidationError, match="uniques"):
        SourceDocument(
            document_id="DOC-DUP",
            filename="dup.pdf",
            pages=[
                SourcePage(page_number=1, text="Page 1"),
                SourcePage(page_number=1, text="Doublon"),
            ],
        )

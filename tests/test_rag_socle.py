"""Tests unitaires du socle RAG Droit & Fiscalite (100 % hors ligne, fixtures synthetiques)."""

from datetime import date

import httpx
import pytest

from src.rag.legifrance import (
    LegifranceClient,
    extract_cross_references,
    format_article_number,
    html_to_plain_text,
    ingest_code_scope,
    parse_code_section_payload,
)
from src.rag.models import (
    CodeScopeEntry,
    CodeSectionTarget,
    CorpusScopeManifest,
    LegalChunk,
    LegalDocument,
    LegalTheme,
    SearchQuery,
    SourceType,
)
from src.rag.repository import SQLiteLegalRepository
from src.rag.scope import load_corpus_scope


def test_load_corpus_scope_manifest_v1() -> None:
    """Verifie que le manifeste YAML V1.1 est valide et couvre les 5 blocs metier."""
    scope = load_corpus_scope()
    assert scope.version == "1.1"
    code_keys = {c.code_key for c in scope.codes}
    assert {"ccp", "cgct", "code_travail", "cg3p", "cgi"}.issubset(code_keys)
    assert any(b.bofip_id == "BOI-TVA-BASE-10-10-50" for b in scope.bofip)
    assert any(b.bofip_id == "BOI-BIC-AMT-20-40-40" for b in scope.bofip)
    assert any("Douai" in j.case_name for j in scope.jurisprudence)


def test_parent_child_retrieval_on_subventions_subtleties() -> None:
    """Verifie que la recherche renvoie aussi la section parente (principe + exception)."""
    parent_doc = LegalDocument(
        doc_id="BOI-TVA-BASE-10-10-10",
        source_type=SourceType.BOFIP,
        source_name="BOFiP",
        title="TVA - Subventions et complements de prix",
        breadcrumb=["TVA", "Base d'imposition", "Subventions"],
        full_text=(
            "§ 10 Principe : les subventions directement liees au prix d'une operation "
            "taxable sont comprises dans la base d'imposition a la TVA (art. 266 CGI).\n"
            "§ 140 Exception : une subvention forfaitaire d'equilibre non liee au prix "
            "est hors champ de la TVA, sous reserve de son impact sur le prorata de deduction."
        ),
        themes=[LegalTheme.SUBVENTION, LegalTheme.TVA],
        effective_from=date(2020, 1, 1),
    )
    chunk_principe = LegalChunk(
        chunk_id="BOI-TVA-BASE-10-10-10#10",
        parent_doc_id="BOI-TVA-BASE-10-10-10",
        source_type=SourceType.BOFIP,
        source_name="BOFiP",
        citation_label="BOI-TVA-BASE-10-10-10 § 10",
        article_number="BOI-TVA-BASE-10-10-10",
        text=(
            "Les subventions directement liees au prix d'une operation taxable "
            "entrent dans la base d'imposition TVA."
        ),
        themes=[LegalTheme.SUBVENTION, LegalTheme.TVA],
        effective_from=date(2020, 1, 1),
    )

    with SQLiteLegalRepository() as repo:
        repo.upsert_batch([parent_doc], [chunk_principe])
        results = repo.search(
            SearchQuery(
                query_text="subvention directement liée au prix TVA",
                themes=[LegalTheme.SUBVENTION],
                source_types=[SourceType.BOFIP],
                include_parent_context=True,
            )
        )

    assert len(results) == 1
    assert results[0].chunk.chunk_id == "BOI-TVA-BASE-10-10-10#10"
    assert results[0].parent_doc is not None
    # Le contexte parent expose aussi l'exception du § 140
    assert "forfaitaire d'equilibre" in results[0].parent_doc.full_text


def test_exact_article_search_and_temporal_filtering() -> None:
    """Verifie la recherche par cote exacte (L. 3135-1) et le filtrage par date de vigueur."""
    doc_old = LegalDocument(
        doc_id="OLD:SEC1",
        source_type=SourceType.CODE,
        source_name="Ordonnance 2016",
        title="Ancien regime modifications",
        full_text="Ancien article 55 applicable avant le 1er avril 2019.",
        themes=[LegalTheme.AVENANT],
        effective_from=date(2016, 4, 1),
        effective_to=date(2019, 3, 31),
    )
    chunk_old = LegalChunk(
        chunk_id="OLD_55",
        parent_doc_id="OLD:SEC1",
        source_type=SourceType.CODE,
        source_name="Ordonnance 2016",
        citation_label="Art. 55 Ordonnance 2016-65",
        article_number="55",
        text="Modification du contrat de concession sans nouvelle mise en concurrence.",
        themes=[LegalTheme.AVENANT],
        effective_from=date(2016, 4, 1),
        effective_to=date(2019, 3, 31),
    )
    doc_ccp = LegalDocument(
        doc_id="CCP:MODIF",
        source_type=SourceType.CODE,
        source_name="Code de la commande publique",
        title="Chapitre V : Modification du contrat de concession",
        full_text="Art. L. 3135-1 CCP : Un contrat de concession peut etre modifie...",
        themes=[LegalTheme.AVENANT],
        effective_from=date(2019, 4, 1),
        effective_to=None,
    )
    chunk_ccp = LegalChunk(
        chunk_id="LEGIARTI_L3135_1",
        parent_doc_id="CCP:MODIF",
        source_type=SourceType.CODE,
        source_name="Code de la commande publique",
        citation_label="Art. L. 3135-1 CCP",
        article_number="L. 3135-1",
        text=(
            "Un contrat de concession peut etre modifie sans nouvelle procedure "
            "de mise en concurrence."
        ),
        themes=[LegalTheme.AVENANT],
        effective_from=date(2019, 4, 1),
        effective_to=None,
    )

    with SQLiteLegalRepository() as repo:
        repo.upsert_batch([doc_old, doc_ccp], [chunk_old, chunk_ccp])

        # Requete en 2025 : seul le CCP est en vigueur
        res_2025 = repo.search(
            SearchQuery(
                query_text="L. 3135-1 modification concession",
                as_of_date=date(2025, 6, 1),
            )
        )
        assert [r.chunk.chunk_id for r in res_2025] == ["LEGIARTI_L3135_1"]

        # Requete en 2017 : seule l'ordonnance 2016 est en vigueur
        res_2017 = repo.search(
            SearchQuery(
                query_text="modification contrat de concession",
                as_of_date=date(2017, 6, 1),
            )
        )
        assert [r.chunk.chunk_id for r in res_2017] == ["OLD_55"]


def test_upsert_is_idempotent() -> None:
    """Re-ingerer un meme document/chunk met a jour sans creer de doublon."""
    doc = LegalDocument(
        doc_id="CGCT:SPIC",
        source_type=SourceType.CODE,
        source_name="CGCT",
        title="SPIC",
        full_text="Version initiale",
        themes=[LegalTheme.SUBVENTION],
    )
    chunk = LegalChunk(
        chunk_id="LEGIARTI_L2224_2",
        parent_doc_id="CGCT:SPIC",
        source_type=SourceType.CODE,
        source_name="CGCT",
        citation_label="Art. L. 2224-2 CGCT",
        article_number="L. 2224-2",
        text="Il est interdit aux communes de prendre en charge dans leur budget propre...",
        themes=[LegalTheme.SUBVENTION],
    )

    with SQLiteLegalRepository() as repo:
        repo.upsert_batch([doc], [chunk])
        updated_chunk = chunk.model_copy(
            update={"text": "Interdiction de subventionner un SPIC sauf exceptions prevues."}
        )
        repo.upsert_batch([doc], [updated_chunk])

        assert repo.count_stats() == {"documents": 1, "chunks": 1}
        hits = repo.search(SearchQuery(query_text="subventionner SPIC L. 2224-2"))
        assert len(hits) == 1
        assert "sauf exceptions" in hits[0].chunk.text


def test_legifrance_parsing_helpers() -> None:
    """Verifie le nettoyage HTML, le formatage des articles et l'extraction de renvois."""
    assert html_to_plain_text("<p>Alinea 1.<br/>Alinea 2.</p>") == "Alinea 1.\nAlinea 2."
    assert format_article_number("L3135-1") == "L. 3135-1"
    assert format_article_number("R. 3135-8") == "R. 3135-8"
    refs = extract_cross_references(
        "Conformement aux articles L. 3135-1 et R. 3135-8 du present code.",
        own_article_number="L. 3135-1",
    )
    assert refs == ["R. 3135-8"]


def test_parse_and_ingest_legifrance_with_mock_transport() -> None:
    """Teste le pipeline complet OAuth2 + /consult/code + ingestion SQLite hors ligne."""
    oauth_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls
        if request.url.path.endswith("/oauth/token"):
            oauth_calls += 1
            return httpx.Response(200, json={"access_token": "fake-token-for-test"})
        if request.url.path.endswith("/consult/code"):
            return httpx.Response(
                200,
                json={
                    "sections": [
                        {
                            "cid": "LEGISCTA_ROOT",
                            "title": "Troisieme partie : Concessions",
                            "sections": [
                                {
                                    "cid": "LEGISCTA_MODIF",
                                    "title": "Chapitre V : Modification du contrat de concession",
                                    "articles": [
                                        {
                                            "id": "LEGIARTI_001",
                                            "num": "L3135-1",
                                            "etat": "VIGUEUR",
                                            "dateDebut": 1554076800000,  # 2019-04-01
                                            "dateFin": 32472144000000,  # 2999 sentinel -> None
                                            "content": (
                                                "<p>Un contrat de concession peut etre modifie "
                                                "selon l'article R. 3135-8.</p>"
                                            ),
                                        },
                                        {
                                            "id": "LEGIARTI_OLD",
                                            "num": "L3135-0",
                                            "etat": "ABROGE",
                                            "content": "<p>Article abroge a ignorer.</p>",
                                        },
                                    ],
                                }
                            ],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    code_entry = CodeScopeEntry(
        code_key="ccp",
        name="Code de la commande publique",
        legifrance_text_id="LEGITEXT000037701019",
        sections=[
            CodeSectionTarget(
                section_cid="LEGISCTA_ROOT",
                label="Concessions",
                themes=[LegalTheme.AVENANT],
            )
        ],
    )
    scope = CorpusScopeManifest(
        version="test",
        description="Scope synthetique",
        codes=[code_entry],
    )

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    with (
        LegifranceClient(
            client_id="dummy-id",
            client_secret="dummy-secret",
            http_client=mock_http,
        ) as client,
        SQLiteLegalRepository() as repo,
    ):
        report = ingest_code_scope(client, repo, scope, as_of=date(2026, 1, 1))
        assert oauth_calls == 1
        assert report.codes_processed == ["ccp"]
        assert report.documents_ingested == 1
        assert report.chunks_ingested == 1

        chunk = repo.get_chunk("LEGIARTI_001")
        assert chunk is not None
        assert chunk.article_number == "L. 3135-1"
        assert chunk.effective_from == date(2019, 4, 1)
        assert chunk.effective_to is None
        assert chunk.cross_references == ["R. 3135-8"]
        assert LegalTheme.AVENANT in chunk.themes
        # L'article abroge ne doit pas etre ingere
        assert repo.get_chunk("LEGIARTI_OLD") is None

        # Verification de recherche sur la base alimentee
        hits = repo.search(SearchQuery(query_text="R. 3135-8 modification concession"))
        assert len(hits) == 1
        assert hits[0].parent_doc is not None
        assert "Chapitre V : Modification" in hits[0].parent_doc.title


def test_legifrance_client_requires_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifie qu'une erreur explicite est levee si les identifiants PISTE sont absents."""
    monkeypatch.delenv("PISTE_CLIENT_ID", raising=False)
    monkeypatch.delenv("PISTE_CLIENT_SECRET", raising=False)

    mock_http = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200)))
    client = LegifranceClient(http_client=mock_http)
    with pytest.raises(ValueError, match="PISTE_CLIENT_ID"):
        client.fetch_article_by_id("LEGIARTI000037739236")


def test_parse_code_section_skips_empty_sections() -> None:
    """Verifie que les sections sans articles en vigueur ne creent pas de document vide."""
    code_entry = CodeScopeEntry(
        code_key="ccp",
        name="Code de la commande publique",
        legifrance_text_id="LEGITEXT000037701019",
    )
    docs, chunks = parse_code_section_payload(
        {"sections": [{"cid": "EMPTY", "title": "Section vide", "articles": []}]},
        code_entry=code_entry,
        section_themes=[LegalTheme.BIENS],
    )
    assert docs == []
    assert chunks == []


def test_exact_article_citation_ranks_above_cross_referencing_article() -> None:
    """L'article exact L. 1224-1 doit remonter avant L. 1224-3 qui ne fait que le citer."""
    parent = LegalDocument(
        doc_id="CTRAV:CH4",
        source_type=SourceType.CODE,
        source_name="Code du travail",
        title="Chapitre IV : Transfert du contrat de travail",
        full_text="L. 1224-1 et L. 1224-3",
        themes=[LegalTheme.PERSONNEL_L1224_1],
    )
    art_1 = LegalChunk(
        chunk_id="ART_1224_1",
        parent_doc_id="CTRAV:CH4",
        source_type=SourceType.CODE,
        source_name="Code du travail",
        citation_label="Art. L. 1224-1 CODE_TRAVAIL",
        article_number="L. 1224-1",
        text="Lorsque survient une modification dans la situation juridique de l'employeur.",
        themes=[LegalTheme.PERSONNEL_L1224_1],
    )
    art_3 = LegalChunk(
        chunk_id="ART_1224_3",
        parent_doc_id="CTRAV:CH4",
        source_type=SourceType.CODE,
        source_name="Code du travail",
        citation_label="Art. L. 1224-3 CODE_TRAVAIL",
        article_number="L. 1224-3",
        text=(
            "Lorsque le transfert du contrat de travail prevu a l'article L. 1224-1 "
            "concerne une personne publique en service public administratif."
        ),
        themes=[LegalTheme.PERSONNEL_L1224_1],
    )
    with SQLiteLegalRepository() as repo:
        repo.upsert_batch([parent], [art_1, art_3])
        hits = repo.search(SearchQuery(query_text="L. 1224-1 transfert contrat travail"))
    assert hits[0].chunk.article_number == "L. 1224-1"


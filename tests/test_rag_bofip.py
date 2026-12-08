"""Tests unitaires du connecteur BOFiP et de l'ingestion chirurgicale CGI (100 % hors ligne)."""

from datetime import date

import httpx

from src.rag.bofip import (
    BofipClient,
    extract_bofip_cross_references,
    ingest_bofip_scope,
    parse_bofip_record,
)
from src.rag.legifrance import LegifranceClient, ingest_code_scope
from src.rag.models import (
    BofipScopeEntry,
    CodeArticleTarget,
    CodeScopeEntry,
    CorpusScopeManifest,
    LegalTheme,
    SearchQuery,
    SourceType,
)
from src.rag.repository import SQLiteLegalRepository


def test_parse_bofip_record_handles_doubled_quotes_and_parent_child() -> None:
    """Verifie le decoupage par division <h1> (parent) et paragraphe § (enfant) sur BOFiP."""
    sample_html = (
        '<h1 id=""I_1"">I. Subventions publiques</h1>'
        '<h2 id=""A_2"">A. Subventions incluses</h2>'
        '<p class=""numero-de-paragraphe-western"">10</p>'
        '<p class=""paragraphe-western"">Les subventions directement liees au prix '
        "sont soumises a la TVA selon l'article 266 du CGI (BOI-TVA-DED-20-10-20).</p>"
        '<h2 id=""B_3"">B. Subventions exclues</h2>'
        '<p class=""numero-de-paragraphe-western"">140</p>'
        '<p class=""paragraphe-western"">Les subventions forfaitaires d\'equilibre '
        "sans lien direct avec le prix sont hors champ de la TVA.</p>"
        '<h1 id=""II_4"">II. Indemnites</h1>'
        '<p class=""numero-de-paragraphe-western"">200</p>'
        '<p class=""paragraphe-western"">Les indemnites de resiliation compensant un '
        "prejudice pur ne sont pas taxables.</p>"
    )
    entry = BofipScopeEntry(
        bofip_id="BOI-TVA-BASE-10-10-50",
        title="TVA - Subventions et indemnites",
        themes=[LegalTheme.SUBVENTION, LegalTheme.TVA],
    )
    record = {
        "identifiant_juridique": "BOI-TVA-BASE-10-10-50",
        "titre": "TVA - Base d'imposition - Subventions et indemnites",
        "debut_de_validite": "2024-12-11",
        "permalien": "https://bofip.impots.gouv.fr/bofip/13552-PGP.html",
        "contenu_html": sample_html,
    }

    docs, chunks = parse_bofip_record(record, entry=entry)

    assert len(docs) == 2
    assert len(chunks) == 3

    chunk_10 = next(c for c in chunks if c.citation_label == "BOI-TVA-BASE-10-10-50 § 10")
    chunk_140 = next(c for c in chunks if c.citation_label == "BOI-TVA-BASE-10-10-50 § 140")
    assert chunk_10.parent_doc_id == chunk_140.parent_doc_id
    assert chunk_10.effective_from == date(2024, 12, 11)
    assert "BOI-TVA-DED-20-10-20" in chunk_10.cross_references
    assert "Art. 266 CGI" in chunk_10.cross_references

    parent_subventions = next(d for d in docs if d.doc_id == chunk_10.parent_doc_id)
    assert "directement liees au prix" in parent_subventions.full_text
    assert "forfaitaires d'equilibre" in parent_subventions.full_text


def test_extract_bofip_cross_references() -> None:
    """Verifie l'extraction des renvois BOI-... et articles CGI (y compris 42 septies, 256 B)."""
    text = (
        "Voir BOI-BIC-AMT-20-40-40, BOI-TVA-BASE-10-10-50, "
        "l'article 42 septies du CGI et l'article 256 B du CGI."
    )
    refs = extract_bofip_cross_references(text, own_bofip_id="BOI-TVA-BASE-10-10-50")
    assert refs == ["BOI-BIC-AMT-20-40-40", "Art. 42 septies CGI", "Art. 256 B CGI"]


def test_ingest_bofip_scope_with_mock_transport_and_missing_id() -> None:
    """Verifie l'ingestion BOFiP, la recherche Parent-Child et le suivi des IDs introuvables."""

    def handler(request: httpx.Request) -> httpx.Response:
        where = request.url.params.get("where", "")
        if "BOI-BIC-AMT-20-40-40" in where:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "identifiant_juridique": "BOI-BIC-AMT-20-40-40",
                            "titre": (
                                "BIC - Amortissements de caducite et entreprises concessionnaires"
                            ),
                            "debut_de_validite": "2012-09-12",
                            "permalien": "https://bofip.impots.gouv.fr/bofip/4524-PGP.html",
                            "contenu_html": (
                                "<h1>I. Amortissements de caducite</h1>"
                                '<p class="numero-de-paragraphe-western">30</p>'
                                "<p>Les entreprises concessionnaires peuvent pratiquer un "
                                "amortissement de caducite sur les biens remis gratuitement.</p>"
                            ),
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"results": []})

    scope = CorpusScopeManifest(
        version="test",
        description="Scope BOFiP test",
        bofip=[
            BofipScopeEntry(
                bofip_id="BOI-BIC-AMT-20-40-40",
                title="Amortissements de caducite",
                themes=[LegalTheme.AMORTISSEMENT_PROVISION, LegalTheme.BIENS],
            ),
            BofipScopeEntry(
                bofip_id="BOI-INEXISTANT-00",
                title="Fiche absente",
                themes=[LegalTheme.TVA],
            ),
        ],
    )

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    with BofipClient(http_client=mock_http) as client, SQLiteLegalRepository() as repo:
        report = ingest_bofip_scope(client, repo, scope)
        assert report.bofip_processed == ["BOI-BIC-AMT-20-40-40"]
        assert report.missing_ids == ["BOI-INEXISTANT-00"]
        assert report.documents_ingested == 1
        assert report.chunks_ingested == 1

        hits = repo.search(
            SearchQuery(
                query_text="BOI-BIC-AMT-20-40-40 amortissement caducite concession",
                source_types=[SourceType.BOFIP],
                themes=[LegalTheme.AMORTISSEMENT_PROVISION],
            )
        )
        assert len(hits) == 1
        assert hits[0].chunk.citation_label == "BOI-BIC-AMT-20-40-40 § 30"
        assert hits[0].parent_doc is not None


def test_ingest_surgical_cgi_articles_via_get_article() -> None:
    """Verifie l'ingestion d'articles unitaires (ex. CGI art. 42 septies) sans bruit."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "fake-token"})
        if request.url.path.endswith("/consult/getArticle"):
            return httpx.Response(
                200,
                json={
                    "article": {
                        "id": "LEGIARTI000046868472",
                        "num": "42 septies",
                        "etat": "VIGUEUR",
                        "dateDebut": 1672531200000,
                        "dateFin": 32472144000000,
                        "texteHtml": (
                            "<p>Les subventions d'equipement accordees a une entreprise "
                            "peuvent etre etalees au rythme de l'amortissement.</p>"
                        ),
                    }
                },
            )
        return httpx.Response(404)

    scope = CorpusScopeManifest(
        version="test",
        description="Scope CGI chirurgical",
        codes=[
            CodeScopeEntry(
                code_key="cgi",
                name="Code general des impots",
                legifrance_text_id="LEGITEXT000006069577",
                articles=[
                    CodeArticleTarget(
                        article_id="LEGIARTI000046868472",
                        label="Etalement subventions d'equipement (art. 42 septies)",
                        themes=[LegalTheme.SUBVENTION, LegalTheme.AMORTISSEMENT_PROVISION],
                    )
                ],
            )
        ],
    )

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    with (
        LegifranceClient(client_id="id", client_secret="sec", http_client=mock_http) as client,
        SQLiteLegalRepository() as repo,
    ):
        report = ingest_code_scope(client, repo, scope, as_of=date(2026, 1, 1))
        assert report.articles_processed == 1
        assert report.chunks_ingested == 1

        hits = repo.search(SearchQuery(query_text="42 septies subventions equipement"))
        assert len(hits) == 1
        assert hits[0].chunk.citation_label == "Art. 42 septies CGI"

"""Tests unitaires de l'ingestion jurisprudence (CETAT/CJUE) et du harnais d'evals RAG."""

from datetime import date

import httpx

from src.rag.evals import (
    EvalBenchmark,
    EvalCase,
    load_eval_benchmark,
    run_retrieval_eval,
)
from src.rag.jurisprudence import ingest_jurisprudence_scope, parse_juri_payload
from src.rag.legifrance import LegifranceClient
from src.rag.models import (
    CorpusScopeManifest,
    JurisprudenceScopeEntry,
    LegalChunk,
    LegalDocument,
    LegalTheme,
    SearchQuery,
    SourceType,
)
from src.rag.repository import SQLiteLegalRepository


def test_load_eval_benchmark_has_20_valid_cases() -> None:
    """Verifie que la batterie YAML contient 20 cas valides couvrant tous les blocs."""
    benchmark = load_eval_benchmark()
    assert len(benchmark.cases) == 20
    categories = {c.category for c in benchmark.cases}
    assert {
        "concessions_ccp",
        "avenants",
        "cgct_dsp",
        "subventions_spic",
        "fctva",
        "social_domaine",
        "fiscalite_bofip",
        "jurisprudence",
    }.issubset(categories)


def test_ingest_jurisprudence_ce_and_cjue_with_mock_transport() -> None:
    """Verifie l'ingestion d'un arret CE via CETAT (/search + /consult/juri) et d'un arret CJUE."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "fake-token"})
        if request.url.path.endswith("/search"):
            return httpx.Response(
                200,
                json={"results": [{"titles": [{"id": "CETATEXT000026810748"}]}]},
            )
        if request.url.path.endswith("/consult/juri"):
            return httpx.Response(
                200,
                json={
                    "text": {
                        "id": "CETATEXT000026810748",
                        "num": "342788",
                        "sommaire": [
                            {
                                "resumePrincipal": (
                                    "Les biens necessaires au fonctionnement du service public "
                                    "appartiennent ab initio a la personne publique."
                                )
                            }
                        ],
                        "texte": (
                            "Considerant que les biens de retour reviennent gratuitement "
                            "a la personne publique a l'expiration de la convention.\n"
                            "Considerant que la valeur nette comptable non amortie "
                            "fait l'objet d'une indemnisation en cas de resiliation anticipee."
                        ),
                    }
                },
            )
        return httpx.Response(404)

    scope = CorpusScopeManifest(
        version="test",
        description="Scope jurisprudence test",
        jurisprudence=[
            JurisprudenceScopeEntry(
                case_name="CE Ass., Commune de Douai",
                court="Conseil d'Etat",
                decision_date=date(2012, 12, 21),
                case_number="342788",
                themes=[LegalTheme.BIENS, LegalTheme.RESILIATION],
                principle_summary="Biens de retour et valeur nette comptable non amortie.",
            ),
            JurisprudenceScopeEntry(
                case_name="CJCE, Office des produits wallons ASBL",
                court="Cour de justice de l'Union europeenne",
                decision_date=date(2001, 11, 22),
                case_number="C-184/00",
                canonical_url="https://eur-lex.europa.eu/legal-content/FR/TXT/?uri=CELEX:62000CJ0184",
                themes=[LegalTheme.SUBVENTION, LegalTheme.TVA],
                principle_summary="Criteres de la subvention directement liee au prix en TVA.",
            ),
        ],
    )

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    with (
        LegifranceClient(client_id="id", client_secret="sec", http_client=mock_http) as client,
        SQLiteLegalRepository() as repo,
    ):
        report = ingest_jurisprudence_scope(client, repo, scope)
        assert report.cases_processed == ["342788", "C-184/00"]
        assert report.fetched_from_cetat == ["342788"]
        assert report.fallback_summary_only == ["C-184/00"]
        assert report.documents_ingested == 2
        assert report.chunks_ingested >= 3

        ce_hits = repo.search(
            SearchQuery(
                query_text="Commune de Douai 342788 biens de retour",
                source_types=[SourceType.JURISPRUDENCE],
            )
        )
        assert len(ce_hits) >= 1
        assert "342788" in ce_hits[0].chunk.citation_label
        assert ce_hits[0].parent_doc is not None
        assert "valeur nette comptable" in ce_hits[0].parent_doc.full_text

        cjue_hits = repo.search(
            SearchQuery(
                query_text="Office des produits wallons C-184/00 subvention TVA",
                source_types=[SourceType.JURISPRUDENCE],
            )
        )
        assert len(cjue_hits) == 1
        assert "C-184/00" in cjue_hits[0].chunk.citation_label


def test_parse_juri_payload_groups_long_decisions() -> None:
    """Verifie le decoupage en blocs d'une decision longue sans tronquer le texte."""
    entry = JurisprudenceScopeEntry(
        case_name="CE, Arret long",
        court="Conseil d'Etat",
        decision_date=date(2020, 1, 1),
        case_number="999999",
        themes=[LegalTheme.AVENANT],
        principle_summary="Synthese.",
    )
    long_body = "\n".join(f"Considerant numero {i} " + ("x" * 400) for i in range(10))
    docs, chunks = parse_juri_payload(
        {"text": {"id": "CETATEXT000099999999", "texte": long_body}},
        entry=entry,
    )
    assert len(docs) == 1
    # 1 chunk synthese + plusieurs extraits
    assert len(chunks) >= 4
    assert chunks[0].chunk_id.endswith("#resume")


def test_run_retrieval_eval_computes_exact_recall_and_mrr() -> None:
    """Verifie le calcul deterministe de Recall@K et MRR sur des cas passes/rates."""
    doc = LegalDocument(
        doc_id="DOC1",
        source_type=SourceType.CODE,
        source_name="CCP",
        title="Modifications",
        full_text="Seuil 10 % R. 3135-8",
        themes=[LegalTheme.AVENANT],
    )
    chunk_1 = LegalChunk(
        chunk_id="C1",
        parent_doc_id="DOC1",
        source_type=SourceType.CODE,
        source_name="CCP",
        citation_label="Art. R. 3135-8 CCP",
        article_number="R. 3135-8",
        text="Modification de faible montant inferieure a 10 % du contrat de concession.",
        themes=[LegalTheme.AVENANT],
    )
    chunk_2 = LegalChunk(
        chunk_id="C2",
        parent_doc_id="DOC1",
        source_type=SourceType.CODE,
        source_name="CCP",
        citation_label="Art. R. 3135-5 CCP",
        article_number="R. 3135-5",
        text="Modification rendue necessaire par des circonstances imprevues 50 %.",
        themes=[LegalTheme.AVENANT],
    )

    benchmark = EvalBenchmark(
        version="test",
        description="Mini benchmark",
        cases=[
            EvalCase(
                case_id="T1",
                category="avenants",
                query_text="R. 3135-8 modification 10 %",
                expected_any_citation=["Art. R. 3135-8 CCP"],
                top_k=2,
            ),
            EvalCase(
                case_id="T2",
                category="fiscalite",
                query_text="sujet absent de la base test",
                expected_any_citation=["BOI-INEXISTANT"],
                top_k=2,
            ),
        ],
    )

    with SQLiteLegalRepository() as repo:
        repo.upsert_batch([doc], [chunk_1, chunk_2])
        report = run_retrieval_eval(repo, benchmark)

    assert report.total_cases == 2
    assert report.passed_cases == 1
    assert report.recall_at_k == 0.5
    assert report.mrr == 0.5
    assert report.by_category == {"avenants": 1.0, "fiscalite": 0.0}
    assert report.failed_case_ids == ["T2"]

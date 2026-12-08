"""Connecteur lecture seule vers l'API Legifrance (PISTE) et pipeline d'ingestion.

Recupere les sections ciblees du manifeste (CCP Concessions, CGCT DSP/SPIC,
Code du travail L. 1224-1, CG3P L. 2125-1), nettoie le HTML officiel, preserve
les dates de vigueur et construit la hierarchie Parent-Child dans le repository.
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from typing import Any

import httpx
from pydantic import BaseModel, Field

from src.rag.models import (
    CodeScopeEntry,
    CorpusScopeManifest,
    LegalChunk,
    LegalDocument,
    LegalTheme,
    SourceType,
)
from src.rag.repository import LegalCorpusRepository

DEFAULT_PISTE_OAUTH_URL = "https://oauth.piste.gouv.fr/api/oauth/token"
DEFAULT_LEGIFRANCE_API_BASE_URL = (
    "https://api.piste.gouv.fr/dila/legifrance/lf-engine-app"
)
_OPEN_ENDED_YEAR_THRESHOLD = 2200

_ARTICLE_REF_RE = re.compile(
    r"\b([LRD]\.\s*\d+(?:-\d+)*(?:\s*(?:bis|ter|quater))?)\b",
    re.IGNORECASE,
)

_KEYWORD_THEME_MAP: tuple[tuple[str, LegalTheme], ...] = (
    ("modification", LegalTheme.AVENANT),
    ("avenant", LegalTheme.AVENANT),
    ("bien", LegalTheme.BIENS),
    ("retour", LegalTheme.BIENS),
    ("reprise", LegalTheme.BIENS),
    ("durée", LegalTheme.DUREE),
    ("duree", LegalTheme.DUREE),
    ("rapport", LegalTheme.RAD_CAR),
    ("compte", LegalTheme.RAD_CAR),
    ("résiliation", LegalTheme.RESILIATION),
    ("resiliation", LegalTheme.RESILIATION),
    ("subvention", LegalTheme.SUBVENTION),
    ("industriels et commerciaux", LegalTheme.SUBVENTION),
    ("transfert du contrat de travail", LegalTheme.PERSONNEL_L1224_1),
    ("redevance", LegalTheme.DOMAINE_PUBLIC),
    ("domaine public", LegalTheme.DOMAINE_PUBLIC),
    ("passation", LegalTheme.PASSATION),
    ("publicité", LegalTheme.PASSATION),
    ("concession", LegalTheme.CONCESSION_DEFINITION),
    ("tarif", LegalTheme.EQUILIBRE_FINANCIER),
    ("équilibre", LegalTheme.EQUILIBRE_FINANCIER),
)


class _HTMLTextExtractor(HTMLParser):
    """Convertit le HTML d'un article Legifrance en texte brut propre."""

    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"p", "br", "li", "div"}:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def get_text(self) -> str:
        joined = "".join(self._parts)
        lines = [" ".join(line.split()) for line in joined.splitlines()]
        return "\n".join(line for line in lines if line)


def html_to_plain_text(raw_html: str) -> str:
    """Nettoie le contenu HTML d'un article Legifrance tout en gardant les alineas."""
    parser = _HTMLTextExtractor()
    parser.feed(raw_html)
    parser.close()
    return parser.get_text()


def _millis_to_date(timestamp_ms: int | float | None) -> date | None:
    """Convertit un timestamp PISTE (millisecondes) en date Python.

    Legifrance encode les textes sans date de fin par un sentinelle en annee 2999 ;
    toute annee >= 2200 est donc normalisee a None (en vigueur sans terme fixe).
    """
    if timestamp_ms is None:
        return None
    dt = datetime.fromtimestamp(float(timestamp_ms) / 1000.0, tz=UTC)
    if dt.year >= _OPEN_ENDED_YEAR_THRESHOLD:
        return None
    return dt.date()


def format_article_number(raw_num: str) -> str:
    """Normalise un numero d'article Legifrance ('L3135-1' -> 'L. 3135-1')."""
    cleaned = raw_num.strip()
    match = re.match(r"^([LRD])\.?\s*(\d.*)$", cleaned)
    if match:
        return f"{match.group(1)}. {match.group(2)}"
    return cleaned


def extract_cross_references(text: str, own_article_number: str | None = None) -> list[str]:
    """Extrait les renvois internes d'articles cites dans le corps d'un texte."""
    refs: list[str] = []
    seen: set[str] = set()
    normalized_own = (
        format_article_number(own_article_number).upper() if own_article_number else None
    )
    for match in _ARTICLE_REF_RE.finditer(text):
        normalized = format_article_number(match.group(1))
        key = normalized.upper()
        if key == normalized_own or key in seen:
            continue
        seen.add(key)
        refs.append(normalized)
    return refs


def infer_themes(
    breadcrumb: Sequence[str],
    text: str,
    fallback_themes: Sequence[LegalTheme],
) -> list[LegalTheme]:
    """Deduit les themes DSP a partir du fil d'Ariane et des themes par defaut."""
    haystack = (" ".join(breadcrumb) + " " + text[:400]).lower()
    inferred: list[LegalTheme] = []
    seen: set[LegalTheme] = set()

    for keyword, theme in _KEYWORD_THEME_MAP:
        if keyword in haystack and theme not in seen:
            seen.add(theme)
            inferred.append(theme)

    if not inferred:
        for theme in fallback_themes:
            if theme not in seen:
                seen.add(theme)
                inferred.append(theme)
    return inferred


def parse_code_section_payload(
    payload: dict[str, Any],
    *,
    code_entry: CodeScopeEntry,
    section_themes: Sequence[LegalTheme],
) -> tuple[list[LegalDocument], list[LegalChunk]]:
    """Transforme la reponse JSON /consult/code en documents parents et chunks enfants.

    Chaque section contenant des articles en vigueur devient un `LegalDocument`
    parent (agregant ses articles pour le Parent-Child Retrieval) et chaque
    article individuel devient un `LegalChunk` indexe.
    """
    documents: list[LegalDocument] = []
    chunks: list[LegalChunk] = []
    short_code = code_entry.code_key.upper()
    fallback_themes = list(section_themes) or list(code_entry.default_themes)

    def walk(sections: list[dict[str, Any]] | None, path: list[str]) -> None:
        for section in sections or []:
            sec_title = (section.get("title") or "").strip()
            sec_cid = section.get("cid") or section.get("id") or "section"
            current_path = [*path, sec_title] if sec_title else list(path)

            active_articles = [
                art
                for art in (section.get("articles") or [])
                if art.get("content") and art.get("etat") == "VIGUEUR"
            ]

            if active_articles:
                doc_id = f"{code_entry.legifrance_text_id}:{sec_cid}"
                doc_article_blocks: list[str] = []
                doc_themes_seen: set[LegalTheme] = set()
                doc_themes: list[LegalTheme] = []
                min_start: date | None = None
                max_end: date | None = None
                has_open_end = False

                for art in active_articles:
                    art_id = str(art.get("id") or art.get("cid"))
                    raw_num = str(art.get("num") or "").strip()
                    formatted_num = format_article_number(raw_num) if raw_num else None
                    plain_text = html_to_plain_text(str(art.get("content") or ""))
                    if not plain_text:
                        continue

                    eff_from = _millis_to_date(art.get("dateDebut"))
                    eff_to = _millis_to_date(art.get("dateFin"))
                    if eff_from and (min_start is None or eff_from < min_start):
                        min_start = eff_from
                    if eff_to is None:
                        has_open_end = True
                    elif max_end is None or eff_to > max_end:
                        max_end = eff_to

                    citation_label = (
                        f"Art. {formatted_num} {short_code}"
                        if formatted_num
                        else f"{short_code} ({art_id})"
                    )
                    chunk_themes = infer_themes(current_path, plain_text, fallback_themes)
                    for theme in chunk_themes:
                        if theme not in doc_themes_seen:
                            doc_themes_seen.add(theme)
                            doc_themes.append(theme)

                    canonical_url = f"https://www.legifrance.gouv.fr/codes/article_lc/{art_id}"
                    chunks.append(
                        LegalChunk(
                            chunk_id=art_id,
                            parent_doc_id=doc_id,
                            source_type=SourceType.CODE,
                            source_name=code_entry.name,
                            citation_label=citation_label,
                            article_number=formatted_num,
                            text=plain_text,
                            cross_references=extract_cross_references(plain_text, formatted_num),
                            themes=chunk_themes,
                            effective_from=eff_from,
                            effective_to=eff_to,
                            status=str(art.get("etat") or "VIGUEUR"),
                            canonical_url=canonical_url,
                        )
                    )
                    doc_article_blocks.append(f"{citation_label}\n{plain_text}")

                if doc_article_blocks:
                    documents.append(
                        LegalDocument(
                            doc_id=doc_id,
                            source_type=SourceType.CODE,
                            source_name=code_entry.name,
                            code_id=code_entry.legifrance_text_id,
                            title=sec_title or code_entry.name,
                            breadcrumb=current_path,
                            full_text="\n\n".join(doc_article_blocks),
                            themes=doc_themes or fallback_themes,
                            effective_from=min_start,
                            effective_to=None if has_open_end else max_end,
                            canonical_url=(
                                f"https://www.legifrance.gouv.fr/codes/section_lc/"
                                f"{code_entry.legifrance_text_id}/{sec_cid}"
                            ),
                        )
                    )

            walk(section.get("sections"), current_path)

    walk(payload.get("sections"), [])
    return documents, chunks


class LegifranceClient:
    """Client HTTP lecture seule pour l'API Legifrance via PISTE (OAuth2)."""

    def __init__(
        self,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        oauth_url: str = DEFAULT_PISTE_OAUTH_URL,
        api_base_url: str = DEFAULT_LEGIFRANCE_API_BASE_URL,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self._client_id = client_id or os.environ.get("PISTE_CLIENT_ID", "")
        self._client_secret = client_secret or os.environ.get("PISTE_CLIENT_SECRET", "")
        self._oauth_url = oauth_url
        self._api_base_url = api_base_url.rstrip("/")
        self._owns_client = http_client is None
        self._http = http_client or httpx.Client(timeout=timeout_seconds)
        self._access_token: str | None = None

    def close(self) -> None:
        """Ferme le client HTTP si cree par cette instance."""
        if self._owns_client:
            self._http.close()

    def __enter__(self) -> LegifranceClient:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _get_token(self) -> str:
        if self._access_token is not None:
            return self._access_token
        if not self._client_id or not self._client_secret:
            raise ValueError(
                "Identifiants PISTE manquants : definir PISTE_CLIENT_ID et PISTE_CLIENT_SECRET."
            )
        response = self._http.post(
            self._oauth_url,
            data={
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "scope": "openid",
            },
        )
        response.raise_for_status()
        token = response.json().get("access_token")
        if not isinstance(token, str) or not token:
            raise RuntimeError("Reponse OAuth2 PISTE invalide : access_token absent.")
        self._access_token = token
        return token

    def _post_json(self, endpoint: str, body: dict[str, Any]) -> dict[str, Any]:
        token = self._get_token()
        response = self._http.post(
            f"{self._api_base_url}/{endpoint.lstrip('/')}",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json=body,
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise RuntimeError(f"Payload inattendu sur {endpoint}.")
        return data

    def fetch_code_section(
        self,
        *,
        text_id: str,
        section_cid: str,
        as_of: date | None = None,
    ) -> dict[str, Any]:
        """Recupere une section de code et ses articles en vigueur a une date donnee."""
        target_date = (as_of or date.today()).isoformat()
        return self._post_json(
            "consult/code",
            {"textId": text_id, "date": target_date, "sctCid": section_cid},
        )

    def fetch_article_by_id(self, article_id: str) -> dict[str, Any]:
        """Recupere un article unitaire par son identifiant LEGIARTI (filet MCP)."""
        return self._post_json("consult/getArticle", {"id": article_id})

    def search_cetat_by_case_number(self, case_number: str) -> str | None:
        """Recherche un identifiant CETATEXT dans le fond CETAT a partir du numero d'arret."""
        payload = self._post_json(
            "search",
            {
                "fond": "CETAT",
                "recherche": {
                    "champs": [
                        {
                            "typeChamp": "NUM_DEC",
                            "criteres": [
                                {
                                    "typeRecherche": "EXACTE",
                                    "valeur": case_number.strip(),
                                    "operateur": "ET",
                                }
                            ],
                            "operateur": "ET",
                        }
                    ],
                    "pageNumber": 1,
                    "pageSize": 3,
                    "operateur": "ET",
                    "sort": "PERTINENCE",
                    "typePagination": "DEFAUT",
                },
            },
        )
        results = payload.get("results") or []
        for item in results:
            titles = item.get("titles") or []
            if titles and isinstance(titles[0], dict) and titles[0].get("id"):
                return str(titles[0]["id"])
        return None

    def fetch_juri_by_id(self, cetat_id: str) -> dict[str, Any]:
        """Recupere le texte integral et les sommaires d'un arret CE/CAA via /consult/juri."""
        return self._post_json("consult/juri", {"textId": cetat_id})


class IngestionReport(BaseModel):
    """Compte-rendu chiffre d'une ingestion dans le socle RAG."""

    as_of_date: date
    codes_processed: list[str] = Field(default_factory=list)
    sections_processed: int = 0
    articles_processed: int = 0
    documents_ingested: int = 0
    chunks_ingested: int = 0


def parse_single_article_payload(
    payload: dict[str, Any],
    *,
    code_entry: CodeScopeEntry,
    article_label: str,
    article_themes: Sequence[LegalTheme],
) -> tuple[list[LegalDocument], list[LegalChunk]]:
    """Convertit la reponse /consult/getArticle en document parent et chunk enfant."""
    art = payload.get("article")
    if not isinstance(art, dict):
        return [], []
    if art.get("etat") and art.get("etat") != "VIGUEUR":
        return [], []

    raw_html = str(art.get("texteHtml") or "")
    plain_text = (
        html_to_plain_text(raw_html)
        if raw_html.strip()
        else str(art.get("texte") or "").strip()
    )
    if not plain_text:
        return [], []

    art_id = str(art.get("id") or art.get("cid"))
    raw_num = str(art.get("num") or "").strip()
    formatted_num = format_article_number(raw_num) if raw_num else None
    short_code = code_entry.code_key.upper()
    citation_label = (
        f"Art. {formatted_num} {short_code}"
        if formatted_num
        else f"{short_code} ({art_id})"
    )
    eff_from = _millis_to_date(art.get("dateDebut"))
    eff_to = _millis_to_date(art.get("dateFin"))
    themes = list(article_themes) or list(code_entry.default_themes)
    canonical_url = f"https://www.legifrance.gouv.fr/codes/article_lc/{art_id}"
    doc_id = f"{code_entry.legifrance_text_id}:{art_id}"

    doc = LegalDocument(
        doc_id=doc_id,
        source_type=SourceType.CODE,
        source_name=code_entry.name,
        code_id=code_entry.legifrance_text_id,
        title=f"{citation_label} - {article_label}",
        breadcrumb=[code_entry.name, article_label],
        full_text=f"{citation_label}\n{plain_text}",
        themes=themes,
        effective_from=eff_from,
        effective_to=eff_to,
        canonical_url=canonical_url,
    )
    chunk = LegalChunk(
        chunk_id=art_id,
        parent_doc_id=doc_id,
        source_type=SourceType.CODE,
        source_name=code_entry.name,
        citation_label=citation_label,
        article_number=formatted_num,
        text=plain_text,
        cross_references=extract_cross_references(plain_text, formatted_num),
        themes=themes,
        effective_from=eff_from,
        effective_to=eff_to,
        status=str(art.get("etat") or "VIGUEUR"),
        canonical_url=canonical_url,
    )
    return [doc], [chunk]


def ingest_code_scope(
    client: LegifranceClient,
    repository: LegalCorpusRepository,
    scope: CorpusScopeManifest,
    *,
    as_of: date | None = None,
    code_keys: Sequence[str] | None = None,
) -> IngestionReport:
    """Ingere les sections et articles unitaires declares dans le manifeste."""
    target_date = as_of or date.today()
    allowed_keys = {key.lower() for key in code_keys} if code_keys else None
    report = IngestionReport(as_of_date=target_date)

    for code_entry in scope.codes:
        if allowed_keys is not None and code_entry.code_key.lower() not in allowed_keys:
            continue

        report.codes_processed.append(code_entry.code_key)
        for section in code_entry.sections:
            payload = client.fetch_code_section(
                text_id=code_entry.legifrance_text_id,
                section_cid=section.section_cid,
                as_of=target_date,
            )
            docs, chunks = parse_code_section_payload(
                payload,
                code_entry=code_entry,
                section_themes=section.themes,
            )
            repository.upsert_batch(docs, chunks)
            report.sections_processed += 1
            report.documents_ingested += len(docs)
            report.chunks_ingested += len(chunks)

        for article_target in code_entry.articles:
            payload = client.fetch_article_by_id(article_target.article_id)
            docs, chunks = parse_single_article_payload(
                payload,
                code_entry=code_entry,
                article_label=article_target.label,
                article_themes=article_target.themes,
            )
            repository.upsert_batch(docs, chunks)
            report.articles_processed += 1
            report.documents_ingested += len(docs)
            report.chunks_ingested += len(chunks)

    return report


"""Chargement et validation Pydantic du manifeste de perimetre RAG."""

from pathlib import Path

import yaml

from src.rag.models import CorpusScopeManifest

DEFAULT_SCOPE_PATH = Path(__file__).resolve().parent / "corpus_scope.yaml"


def load_corpus_scope(scope_path: Path | None = None) -> CorpusScopeManifest:
    """Charge et valide le manifeste YAML du perimetre juridique/fiscal V1."""
    path = scope_path or DEFAULT_SCOPE_PATH
    raw_content = path.read_text(encoding="utf-8")
    parsed = yaml.safe_load(raw_content)
    return CorpusScopeManifest.model_validate(parsed)

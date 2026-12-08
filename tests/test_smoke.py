"""Test de fumee (smoke test) verifiant que le socle Python AuditSP est operationnel."""

import importlib

import pydantic
import pytest


@pytest.mark.parametrize(
    "module_name",
    [
        "src",
        "src.ingestion",
        "src.rag",
        "src.agent",
        "src.deterministic",
        "src.export",
    ],
)
def test_architecture_packages_are_importable(module_name: str) -> None:
    """Verifie que chaque couche de l'architecture cible est importable en Python."""
    module = importlib.import_module(module_name)
    assert module is not None


def test_pydantic_v2_is_available() -> None:
    """Verifie que Pydantic v2 est installe pour valider les schemas JSON."""
    major_version = int(pydantic.__version__.split(".")[0])
    assert major_version >= 2

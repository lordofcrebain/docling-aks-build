import os
from pathlib import Path

import pytest

from doc2json.config import Settings
from doc2json.converter import Converter
from doc2json.service import Doc2Json

FIXTURES = Path(__file__).parent / "fixtures"


def models_available() -> bool:
    """PDF/scan tests need Docling's layout and table models (baked into the container image)."""
    if os.environ.get("DOC2JSON_TEST_MODELS") == "1":
        return True
    art = os.environ.get("DOCLING_ARTIFACTS_PATH")
    return bool(art) and Path(art).is_dir() and any(Path(art).iterdir())


def pytest_collection_modifyitems(config, items):
    if models_available():
        return
    skip = pytest.mark.skip(reason="Docling-Modelle nicht verfügbar (DOCLING_ARTIFACTS_PATH); läuft im Container-Build")
    for item in items:
        if "models" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(warmup=False, api_keys="", blob_account_url="", queue_account_url="")


@pytest.fixture(scope="session")
def converter(settings) -> Converter:
    return Converter(settings)


@pytest.fixture(scope="session")
def service(settings, converter) -> Doc2Json:
    return Doc2Json(settings, converter)


@pytest.fixture
def fixture_bytes():
    def _read(name: str) -> bytes:
        return (FIXTURES / name).read_bytes()

    return _read

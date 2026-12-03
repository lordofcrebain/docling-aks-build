import io
import zipfile

import pytest

from doc2json.detect import UnsupportedFormat, detect
from doc2json.metadata import extract_metadata

EXPECTED = {
    "angebot.docx": "docx",
    "angebot.doc": "doc",
    "kundenliste.xlsx": "xlsx",
    "kundenliste.xls": "xls",
    "projektstatus.pptx": "pptx",
    "projektstatus.ppt": "ppt",
    "wartungsbericht.pdf": "pdf",
    "scan_wartungsbericht.pdf": "pdf",
    "anfrage.eml": "eml",
    "messwerte.csv": "csv",
    "seite.html": "html",
    "scan_seite.png": "png",
}


@pytest.mark.parametrize("name,fmt", EXPECTED.items())
def test_detects_fixture(fixture_bytes, name, fmt):
    assert detect(fixture_bytes(name), name).format == fmt


@pytest.mark.parametrize("name,fmt", [(n, f) for n, f in EXPECTED.items() if f not in ("csv", "eml")])
def test_detection_ignores_filename(fixture_bytes, name, fmt):
    """Content decides: no extension and a wrong extension give the same result."""
    data = fixture_bytes(name)
    assert detect(data, None).format == fmt
    assert detect(data, "irgendwas.pdf" if fmt != "pdf" else "irgendwas.docx").format == fmt


def test_rejects_empty():
    with pytest.raises(UnsupportedFormat):
        detect(b"", "leer.pdf")


def test_rejects_unknown_binary():
    with pytest.raises(UnsupportedFormat):
        detect(bytes(range(256)) * 10, "blob.bin")


def test_rejects_plain_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("readme.txt", "hallo")
    with pytest.raises(UnsupportedFormat):
        detect(buf.getvalue(), "archiv.zip")


def test_plain_text_is_markdown():
    assert detect("# Notiz\n\nEin kurzer Text.".encode(), "notiz.txt").format == "md"


def test_metadata_ooxml_and_ole(fixture_bytes):
    assert extract_metadata(fixture_bytes("angebot.docx"), "docx")["author"] == "Max Mustermann"
    assert extract_metadata(fixture_bytes("angebot.doc"), "doc").get("title") == "Angebot KI-Workshop"
    assert extract_metadata(fixture_bytes("wartungsbericht.pdf"), "pdf")["page_count"] == 2
